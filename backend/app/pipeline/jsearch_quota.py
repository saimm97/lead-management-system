"""The "Fetch from JSearch" button: one request per click, a cooldown between clicks, a monthly cap.

Free plan: 200 requests a month. 200 / 30 days ≈ 6 a day, so after each click the button is locked for
24 / 6 = 4 hours (JSEARCH_COOLDOWN_HOURS), and it stops for the month at JSEARCH_MONTHLY_LIMIT.
The request is counted before it is sent, because the API counts it even if the call fails.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_pipeline import PipelineBoard, SourceUsage
from app.pipeline.sources import jsearch
from app.pipeline.sources.base import BoardResult

SOURCE = "jsearch"


class QuotaBlocked(Exception):
    def __init__(self, reason: str, retry_after: int = 0):
        super().__init__(reason)
        self.reason = reason
        self.retry_after = retry_after


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def configured() -> bool:
    return bool(settings.jsearch_api_key or settings.rapidapi_key)


async def _usage(db: AsyncSession) -> SourceUsage:
    month = _now().strftime("%Y-%m")
    row = await db.scalar(select(SourceUsage).where(SourceUsage.source == SOURCE, SourceUsage.month == month))
    if row is None:
        previous = await db.scalar(select(SourceUsage).where(SourceUsage.source == SOURCE).order_by(SourceUsage.id.desc()).limit(1))
        row = SourceUsage(source=SOURCE, month=month, requests=0, next_query=previous.next_query if previous else 0,
                          last_used_at=previous.last_used_at if previous else None, last_result=previous.last_result if previous else None)
        db.add(row)
        await db.flush()
    return row


async def status(db: AsyncSession) -> dict:
    usage = await _usage(db)
    await db.commit()
    next_at = usage.last_used_at + timedelta(hours=settings.jsearch_cooldown_hours) if usage.last_used_at else None
    wait = max(0, int((next_at - _now()).total_seconds())) if next_at else 0
    left = max(0, settings.jsearch_monthly_limit - usage.requests)
    return {
        "configured": configured(),
        "used": usage.requests,
        "limit": settings.jsearch_monthly_limit,
        "left": left,
        "cooldown_hours": settings.jsearch_cooldown_hours,
        "retry_after": wait if left else 0,
        "available": configured() and left > 0 and wait == 0,
        "next_query": jsearch.QUERIES[usage.next_query % len(jsearch.QUERIES)],
        "last_result": usage.last_result,
        "last_used_at": usage.last_used_at,
    }


async def run_fetch(db: AsyncSession, get=None) -> dict:
    """One JSearch request: fetch, run it through the normal gate, store, summarise."""
    from app.pipeline.ingest import ingest_board
    from app.pipeline.maintenance import MaintenanceStats, revalidate_open_jobs
    from app.services.ai_pipeline import embed_texts

    if not configured():
        raise QuotaBlocked("JSearch is not set up: add JSEARCH_API_KEY to .env")
    usage = await _usage(db)
    if usage.requests >= settings.jsearch_monthly_limit:
        raise QuotaBlocked(f"This month's {settings.jsearch_monthly_limit} JSearch requests are used up")
    if usage.last_used_at:
        wait = int((usage.last_used_at + timedelta(hours=settings.jsearch_cooldown_hours) - _now()).total_seconds())
        if wait > 0:
            raise QuotaBlocked("JSearch was used recently", retry_after=wait)

    query = jsearch.QUERIES[usage.next_query % len(jsearch.QUERIES)]
    usage.requests += 1
    usage.last_used_at = _now()
    usage.next_query = (usage.next_query + 1) % len(jsearch.QUERIES)
    await db.commit()

    board = await db.scalar(select(PipelineBoard).where(PipelineBoard.ats == SOURCE, PipelineBoard.slug == "button"))
    if board is None:
        board = PipelineBoard(ats=SOURCE, slug="button", company="JSearch (Google for Jobs)", active=True)
        db.add(board)
        await db.flush()
    try:
        result = await jsearch.fetch(query, get=get)
    except Exception as exc:  # counted anyway: the API counts failed calls too
        result = BoardResult([], complete=False, error=f"{type(exc).__name__}: {exc}"[:300], can_close=False)
    stats = await ingest_board(
        db, board, result, embed=embed_texts, today=_now().date(), max_age_days=settings.pipeline_max_age_days,
        close_after=settings.pipeline_close_after_misses,
    )
    await db.commit()
    await revalidate_open_jobs(db, stats=MaintenanceStats())
    publishers = Counter((job.publisher or "Unknown") for job in result.jobs)
    summary = {
        "query": query,
        "fetched": len(result.jobs),
        "kept": stats.seen,
        "new": stats.inserted,
        "duplicates": stats.duplicates,
        "rejected": stats.rejected + stats.too_old,
        "reasons": dict(sorted(stats.reasons.items(), key=lambda kv: -kv[1])[:6]),
        "publishers": dict(publishers.most_common(10)),
        "boards_discovered": stats.boards_discovered,
        "error": result.error,
        "at": _now().isoformat(),
    }
    usage = await _usage(db)
    usage.last_result = summary
    await db.commit()
    return summary
