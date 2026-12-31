"""Bright Data runs: LinkedIn (+ Indeed, Glassdoor) jobs within the free 5,000 credits a month.

Budget: BRIGHTDATA_MONTHLY_LIMIT records (default 4,500, leaving a margin under the 5,000 free credits).
A run happens every BRIGHTDATA_RUN_HOURS (default 8 h, so 3 a day) and may spend
remaining budget / remaining runs this month, so the month's credits are spread evenly and used up
by the end of the month. Each run is split between the datasets by Dataset.share and rotates the
search keywords. Records are counted when they are delivered (that is what Bright Data bills), and
the request itself carries limit_per_input / limit_multiple_results so it can never deliver more.

A run waits for its snapshots (Bright Data builds them in the background). If the wait times out,
the snapshot ids are kept and collected by the next run, so paid-for records are never lost.
"""

from __future__ import annotations

import asyncio
import calendar
from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.models.ai_pipeline import PipelineBoard, SourceUsage
from app.pipeline.sources import brightdata
from app.pipeline.sources.base import BoardResult

SOURCE = "brightdata"


class QuotaBlocked(Exception):
    def __init__(self, reason: str, retry_after: int = 0):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def configured() -> bool:
    return bool(settings.brightdata_api_key)


async def _usage(db: AsyncSession) -> SourceUsage:
    month = _now().strftime("%Y-%m")
    row = await db.scalar(select(SourceUsage).where(SourceUsage.source == SOURCE, SourceUsage.month == month))
    if row is None:
        previous = await db.scalar(select(SourceUsage).where(SourceUsage.source == SOURCE).order_by(SourceUsage.id.desc()).limit(1))
        carry = dict(previous.last_result or {}) if previous else {}
        row = SourceUsage(source=SOURCE, month=month, requests=0, next_query=previous.next_query if previous else 0,
                          last_used_at=previous.last_used_at if previous else None, last_result=carry or None)
        db.add(row)
        await db.flush()
    return row


def _save_state(usage: SourceUsage, state: dict) -> None:
    """JSON columns do not notice in-place changes; always store a fresh copy and mark it changed."""
    usage.last_result = dict(state)
    flag_modified(usage, "last_result")


def run_budget(used: int, now: datetime | None = None) -> int:
    """Records this run may spend: what is left this month spread over the runs still to come."""
    now = now or _now()
    left = max(0, settings.brightdata_monthly_limit - used)
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    hours_left = (days_in_month - now.day) * 24 + (24 - now.hour)
    runs_left = max(1, int(hours_left // max(1, settings.brightdata_run_hours)))
    return min(left, 500, max(10, -(-left // runs_left)))  # 500: keep one snapshot a sensible size


def plan(budget: int, start: int) -> list[tuple[brightdata.Dataset, list[str], int]]:
    """[(dataset, keywords, records)] for one run: shares per dataset, about brightdata_per_query per keyword."""
    out = []
    per_query = max(1, settings.brightdata_per_query)
    for dataset in brightdata.DATASETS.values():
        records = int(budget * dataset.share)
        if records < 3:
            continue
        n = max(1, min(len(dataset.queries), records // per_query))
        keywords = [dataset.queries[(start + i) % len(dataset.queries)] for i in range(n)]
        out.append((dataset, keywords, records))
    return out


async def status(db: AsyncSession) -> dict:
    usage = await _usage(db)
    await db.commit()
    state = usage.last_result or {}
    last = state.get("summary") or {}
    failed_start = bool(last) and not last.get("datasets") and not state.get("pending") and bool(last.get("errors"))
    # A run that never started (all triggers refused) does not count towards the 8-hour gap.
    next_at = usage.last_used_at + timedelta(hours=settings.brightdata_run_hours) if usage.last_used_at and not failed_start else None
    wait = max(0, int((next_at - _now()).total_seconds())) if next_at else 0
    left = max(0, settings.brightdata_monthly_limit - usage.requests)
    return {
        "configured": configured(),
        "used": usage.requests,
        "limit": settings.brightdata_monthly_limit,
        "free_credits": 5000,
        "left": left,
        "run_hours": settings.brightdata_run_hours,
        "next_run_budget": run_budget(usage.requests) if left else 0,
        "retry_after": wait if left else 0,
        "running": bool(state.get("running")),
        "pending": state.get("pending") or [],
        "available": configured() and left > 0 and wait == 0 and not state.get("running"),
        "last_result": state.get("summary"),
        "last_used_at": usage.last_used_at,
    }


async def _collect(snapshot: str, deadline: datetime) -> list[dict] | None:
    while _now() < deadline:
        info = await brightdata.progress(snapshot)
        state = (info.get("status") or "").lower()
        if state in ("failed", "canceled"):
            raise brightdata.BrightDataError(f"snapshot {snapshot} {state}: {info.get('error_message') or ''}"[:300])
        if state == "ready":
            records = await brightdata.download(snapshot)
            if records is not None:
                return records
        await asyncio.sleep(15)
    return None


async def run(db: AsyncSession, *, force: bool = False, embed=None) -> dict:
    """One scheduled or button run. Raises QuotaBlocked when it may not run now."""
    from app.pipeline.ingest import ingest_board
    from app.pipeline.maintenance import MaintenanceStats, revalidate_open_jobs
    from app.services.ai_pipeline import embed_texts

    if not configured():
        raise QuotaBlocked("Bright Data is not set up: add BRIGHTDATA_API_KEY to .env")
    usage = await _usage(db)
    state = dict(usage.last_result or {})
    if state.get("running") and state.get("running_since") and _now() - datetime.fromisoformat(state["running_since"]) < timedelta(minutes=settings.brightdata_wait_minutes + 10):
        raise QuotaBlocked("A Bright Data run is already in progress", retry_after=60)
    pending: list[dict] = list(state.get("pending") or [])
    if not pending:
        if usage.requests >= settings.brightdata_monthly_limit:
            raise QuotaBlocked(f"This month's {settings.brightdata_monthly_limit} Bright Data records are used up")
        if not force and usage.last_used_at:
            wait = int((usage.last_used_at + timedelta(hours=settings.brightdata_run_hours) - _now()).total_seconds())
            if wait > 0:
                raise QuotaBlocked("Bright Data ran recently", retry_after=wait)

    started = _now()
    state.update(running=True, running_since=started.isoformat())
    _save_state(usage, state)
    errors: list[str] = []
    budget = 0
    if not pending:
        budget = run_budget(usage.requests)
        previous_used_at = usage.last_used_at
        usage.last_used_at = started
        start = usage.next_query
        usage.next_query = (usage.next_query + 2) % 1000
        await db.commit()
        for dataset, keywords, records in plan(budget, start):
            try:
                snapshot = await brightdata.trigger(dataset, keywords, settings.brightdata_per_query, records)
                pending.append({"dataset": dataset.key, "snapshot": snapshot, "keywords": keywords, "cap": records})
            except Exception as exc:  # noqa: BLE001 - one dataset failing must not stop the others
                errors.append(str(exc)[:300])
        if not pending:
            usage.last_used_at = previous_used_at  # nothing started (e.g. account not active): no 8-hour wait
        state["pending"] = pending
        _save_state(usage, state)
        await db.commit()
    else:
        await db.commit()

    board = await db.scalar(select(PipelineBoard).where(PipelineBoard.ats == SOURCE, PipelineBoard.slug == "jobs"))
    if board is None:
        board = PipelineBoard(ats=SOURCE, slug="jobs", company="Bright Data (LinkedIn, Indeed, Glassdoor)", active=True)
        db.add(board)
        await db.flush()

    deadline = _now() + timedelta(minutes=settings.brightdata_wait_minutes)
    per_dataset: dict[str, dict] = {}
    publishers: Counter[str] = Counter()
    totals = Counter()
    reasons: Counter[str] = Counter()
    still_pending = []
    ready_items: list[tuple[dict, list[dict]]] = []
    waiting = [p for p in pending if p.get("dataset") in brightdata.DATASETS]
    # Take each snapshot as soon as it is ready, whichever site finishes first.
    while waiting and _now() < deadline:
        for item in list(waiting):
            try:
                info = await brightdata.progress(item["snapshot"])
                state_ = (info.get("status") or "").lower()
                if state_ in ("failed", "canceled"):
                    errors.append(f"{item['dataset']} snapshot {state_}: {info.get('error_message') or ''}"[:300])
                    waiting.remove(item)
                elif state_ == "ready":
                    records = await brightdata.download(item["snapshot"])
                    if records is not None:
                        ready_items.append((item, records))
                        waiting.remove(item)
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc)[:300])
                waiting.remove(item)
        if waiting:
            await asyncio.sleep(15)
    still_pending = waiting
    for item, records in ready_items:
        dataset = brightdata.DATASETS[item["dataset"]]
        jobs, bad = brightdata.parse(dataset, records, started.date())
        usage = await _usage(db)
        usage.requests += len(records)  # Bright Data bills every delivered record
        await db.commit()
        result = BoardResult(jobs, complete=False, error=None, can_close=False)
        stats = await ingest_board(db, board, result, embed=embed or embed_texts, today=started.date(),
                                   max_age_days=settings.pipeline_max_age_days, close_after=settings.pipeline_close_after_misses)
        await db.commit()
        per_dataset[dataset.label] = {"records": len(records), "jobs": len(jobs), "errors": bad, "kept": stats.seen,
                                      "new": stats.inserted, "duplicates": stats.duplicates,
                                      "fields": sorted(records[0].keys())[:45] if records and isinstance(records[0], dict) else []}
        publishers[dataset.label] += len(jobs)
        totals.update(records=len(records), kept=stats.seen, new=stats.inserted, duplicates=stats.duplicates,
                      rejected=stats.rejected + stats.too_old, boards_discovered=stats.boards_discovered)
        reasons.update(stats.reasons)
        if bad and not jobs:
            errors.append(f"{dataset.label}: {bad} error rows, e.g. {str(records[0])[:200]}")

    if per_dataset:
        await revalidate_open_jobs(db, stats=MaintenanceStats())
    usage = await _usage(db)
    summary = {
        "budget": budget, **dict(totals), "datasets": per_dataset, "reasons": dict(reasons.most_common(6)),
        "errors": errors, "waiting": [p["dataset"] for p in still_pending], "at": _now().isoformat(),
        "used_after": usage.requests,
    }
    _save_state(usage, {"running": False, "pending": still_pending, "summary": summary})
    await db.commit()
    return summary
