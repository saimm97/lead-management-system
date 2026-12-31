"""Ingest job sources: fetch, filter, upsert, and close jobs that are gone.

Every source (company ATS boards and remote-job aggregators) goes through the same gate in `accept_job`:
a software engineering title, a real publication date within the age cap, and a remote role open to US
candidates (see us_eligibility). Nothing else is stored.

Closing rules:
  * A job is seen when it appears in a fetch of its board.
  * ATS boards list every open job: an open job missing from a complete fetch gets missed_fetches += 1;
    at the limit it is closed.
  * Aggregators list only recent jobs, so a missing job is not closed; the link check and age cap do it.
  * A failed or partial fetch never closes anything.
  * Closing sets expires_at to yesterday so every list filter hides the job.

The same job posted on two sources (same company and title) is stored once. Company boards are read
before aggregators so the employer's own posting wins.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_pipeline import STATUS_NEW, AiPipelineJob, PipelineBoard
from app.pipeline.sources import ADAPTERS, SOURCES, is_aggregator, source_label
from app.pipeline.sources.base import BoardNotFound, BoardResult, NormalizedJob
from app.pipeline.companies import company_key, upsert_company
from app.pipeline.quality import not_a_lead, role_family_with_stack, role_level, score_job
from app.pipeline.tech import detect_technologies, is_technical_job
from app.pipeline.us_eligibility import classify
from app.services.ai_pipeline import EmbedFn, embed_texts, embeddings_enabled, job_embed_text

logger = logging.getLogger(__name__)

DESCRIPTION_CAP = 20000
MIN_DESCRIPTION = 200  # a listing with less text than this gives an SDR nothing to work with


@dataclass
class IngestStats:
    boards: int = 0
    failed_boards: int = 0
    skipped_boards: int = 0
    seen: int = 0
    inserted: int = 0
    updated: int = 0
    closed: int = 0
    rejected: int = 0
    too_old: int = 0
    duplicates: int = 0
    adopted: int = 0
    boards_discovered: int = 0
    new_companies: int = 0
    reasons: dict = field(default_factory=dict)  # why postings were rejected, e.g. {"not remote": 120}

    def add(self, other: "IngestStats") -> None:
        for name in self.__dataclass_fields__:
            if name == "reasons":
                for reason, count in other.reasons.items():
                    self.reasons[reason] = self.reasons.get(reason, 0) + count
            else:
                setattr(self, name, getattr(self, name) + getattr(other, name))


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _excerpt(text: str) -> str:
    return " ".join(text.split())[:500]


def dedupe_key(company: str, title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", f"{company}|{title}".lower())


def accept_job(job: NormalizedJob, today: date, max_age_days: int) -> tuple[dict | None, str]:
    """Return (row fields, "") for a job worth storing, or (None, reason)."""
    if not is_technical_job(job.title):
        return None, "not technical"
    if job.posted_at is None:
        return None, "no date"
    if job.posted_at > today + timedelta(days=1):
        return None, "future date"
    if (today - job.posted_at).days > max_age_days:
        return None, "too old"
    if job.expires_at is not None and job.expires_at < today:
        return None, "too old"
    verdict = classify(
        job.location,
        workplace_type=job.workplace_type,
        is_remote=job.is_remote,
        title=job.title,
        description=job.description,
        secondary_locations=job.secondary_locations,
        country_codes=job.country_codes,
    )
    if not verdict.eligible:
        return None, verdict.reason
    refusal = not_a_lead(job.title, job.company, job.description)
    if refusal:
        return None, refusal
    if len((job.description or "").strip()) < MIN_DESCRIPTION:
        return None, "no description"
    expires = job.posted_at + timedelta(days=max_age_days)
    if job.expires_at is not None:
        expires = min(expires, job.expires_at)
    description = (job.description or "")[:DESCRIPTION_CAP]
    technologies = detect_technologies(job.title, description)
    salary = (job.compensation or None) and str(job.compensation)[:200]
    quality = score_job(
        title=job.title, company=job.company, ats=job.ats, scope=verdict.scope, description=description,
        technologies=technologies, salary=salary, posted_at=job.posted_at, today=today, applicants=job.applicants,
    )
    return {
        "company": job.company[:255],
        "company_key": company_key(job.company),
        "title": job.title[:500],
        "source": source_label(job.ats),
        "publisher": job.publisher,
        "applicants": job.applicants,
        "url": job.url[:1000],
        "posted_at": job.posted_at,
        "expires_at": expires,
        "technologies": technologies,
        "location": (job.location or "Remote")[:500],
        "countries": list(verdict.countries),
        "excerpt": _excerpt(description),
        "description": description,
        "salary": salary,
        "scope": verdict.scope,
        "role_family": role_family_with_stack(job.title, technologies),
        "role_level": role_level(job.title),
        "quality": quality.score,
        "quality_notes": quality.notes,
        "ats": job.ats,
        "external_id": str(job.external_id)[:100],
    }, ""


async def _open_keys(db: AsyncSession, today: date) -> dict[str, int]:
    """dedupe key -> board id of open jobs, for cross-source duplicate detection."""
    rows = await db.execute(
        select(AiPipelineJob.company, AiPipelineJob.title, AiPipelineJob.board_id).where(
            AiPipelineJob.closed_at.is_(None),
            (AiPipelineJob.expires_at.is_(None)) | (AiPipelineJob.expires_at >= today),
        )
    )
    return {dedupe_key(company, title): board_id for company, title, board_id in rows.all()}


async def ingest_board(
    db: AsyncSession,
    board: PipelineBoard,
    result: BoardResult,
    *,
    embed: EmbedFn,
    today: date,
    max_age_days: int,
    close_after: int,
    open_keys: dict[str, int] | None = None,
) -> IngestStats:
    stats = IngestStats(boards=1)
    now = _now()
    board.last_checked_at = now
    if result.error and not result.jobs:
        board.last_error = result.error[:300]
        board.consecutive_failures += 1
        stats.failed_boards = 1
        return stats
    board.last_error = result.error[:300] if result.error else None
    board.consecutive_failures = 0
    open_keys = open_keys if open_keys is not None else {}

    rows: dict[str, dict] = {}
    refused: dict[str, str] = {}
    linked: dict[tuple[str, str], str] = {}  # company boards linked from accepted postings -> company name
    for job in result.jobs:
        fields, reason = accept_job(job, today, max_age_days)
        if fields is not None:
            for link in job.links:
                ats, _, slug = link.partition(":")
                if ats in SOURCES and slug and (ats, slug) != (board.ats, board.slug):
                    linked.setdefault((ats, slug), job.company)
        if fields is None:
            refused[job.url] = reason
            if reason == "too old":
                stats.too_old += 1
            else:
                stats.rejected += 1
                stats.reasons[reason] = stats.reasons.get(reason, 0) + 1
            continue
        rows[fields["url"]] = fields
    stats.seen = len(rows)

    existing_rows = (await db.execute(select(AiPipelineJob).where(AiPipelineJob.board_id == board.id))).scalars().all()
    existing = {job.url: job for job in existing_rows}

    # Rows stored before boards existed (no board) are taken over by the board that lists them,
    # so the board can close them when they come down.
    unowned = [url for url in rows if url not in existing]
    for start in range(0, len(unowned), 500):
        chunk = unowned[start : start + 500]
        orphans = (
            await db.execute(select(AiPipelineJob).where(AiPipelineJob.url.in_(chunk), AiPipelineJob.board_id.is_(None)))
        ).scalars().all()
        for orphan in orphans:
            orphan.board_id = board.id
            orphan.ats = board.ats
            existing[orphan.url] = orphan
            stats.adopted += 1

    fresh: list[dict] = []
    for url, fields in rows.items():
        if url in existing:
            continue
        key = dedupe_key(fields["company"], fields["title"])
        owner = open_keys.get(key)
        if owner is not None and owner != board.id:
            stats.duplicates += 1
            continue
        fresh.append(fields)
    if fresh and embeddings_enabled():
        vectors = await embed([job_embed_text(fields) for fields in fresh])
        for fields, vector in zip(fresh, vectors):
            fields["embedding"] = vector

    for fields in fresh:
        try:
            async with db.begin_nested():
                db.add(
                    AiPipelineJob(
                        **fields,
                        board_id=board.id,
                        status=STATUS_NEW,
                        last_seen_at=now,
                        missed_fetches=0,
                    )
                )
            stats.inserted += 1
            open_keys[dedupe_key(fields["company"], fields["title"])] = board.id
        except IntegrityError:
            stats.duplicates += 1  # the URL is already stored by another source
    for url, fields in rows.items():
        job = existing.get(url)
        if job is None:
            continue
        job.last_seen_at = now
        job.missed_fetches = 0
        job.expires_at = fields["expires_at"]
        if job.closed_at is not None and job.close_reason != "link dead":
            job.closed_at = None
            job.close_reason = None
        job.location = fields["location"]
        job.countries = fields["countries"]
        job.scope = fields["scope"]
        job.description = fields["description"] or job.description
        job.excerpt = fields["excerpt"] or job.excerpt
        job.technologies = fields["technologies"]
        job.salary = fields["salary"] or job.salary
        job.source = fields["source"]
        job.role_family = fields["role_family"]
        job.role_level = fields["role_level"]
        job.quality = fields["quality"]
        job.quality_notes = fields["quality_notes"]
        job.company_key = fields["company_key"]
        job.publisher = fields["publisher"] or job.publisher
        job.applicants = fields["applicants"] if fields["applicants"] is not None else job.applicants
        stats.updated += 1

    stats.boards_discovered = await _add_linked_boards(db, linked)
    if board.ats == "hackernews":
        # Companies posting in Hacker News "Who is hiring" are almost always startups.
        for fields in rows.values():
            await upsert_company(db, fields["company"], "hn", is_startup=True)

    # A stored job that the source still lists but that no longer passes the gate (rules tightened,
    # or the posting changed to hybrid) is closed now instead of lingering.
    for url, reason in refused.items():
        job = existing.get(url)
        if job is not None and job.closed_at is None:
            job.closed_at = today
            job.close_reason = (reason or "no longer eligible")[:100]
            job.expires_at = today - timedelta(days=1)
            stats.closed += 1

    if result.complete:
        board.last_complete_at = now
        board.job_count = len(rows)
        if result.can_close:
            for url, job in existing.items():
                if url in rows or job.closed_at is not None:
                    continue
                job.missed_fetches += 1
                if job.missed_fetches >= close_after:
                    job.closed_at = today
                    job.close_reason = "removed from board"
                    job.expires_at = today - timedelta(days=1)
                    stats.closed += 1
    await db.flush()
    return stats


MANUAL_MIN_INTERVAL = 15  # a Refresh click may re-read a board after 15 minutes (sources that ask for more keep theirs)


MAX_LINKED_PER_BOARD = 25


async def _add_linked_boards(db: AsyncSession, linked: dict[tuple[str, str], str]) -> int:
    """Create boards for company job boards found in postings. They are fetched from the next run on."""
    if not linked:
        return 0
    existing = {(a, s.lower()) for a, s in (await db.execute(select(PipelineBoard.ats, PipelineBoard.slug))).all()}
    added = 0
    for (ats, slug), company in list(linked.items())[:MAX_LINKED_PER_BOARD]:
        if (ats, slug.lower()) in existing:
            continue
        db.add(PipelineBoard(ats=ats, slug=slug, company=(company or slug)[:255], active=True))
        existing.add((ats, slug.lower()))
        added += 1
    return added


def _due(board: PipelineBoard, now: datetime, force: bool, manual: bool = False) -> bool:
    if force or board.last_checked_at is None:
        return True
    info = SOURCES.get(board.ats)
    minutes = info.min_interval_minutes if info else 60
    if manual and minutes <= 60:
        minutes = MANUAL_MIN_INTERVAL
    # A small grace period so an hourly schedule does not skip a board checked 59 minutes ago.
    return (now - board.last_checked_at) >= timedelta(minutes=max(0, minutes - 5))


async def ingest_boards(
    db: AsyncSession,
    *,
    adapters: dict | None = None,
    embed: EmbedFn = embed_texts,
    today: date | None = None,
    ats: str | None = None,
    force: bool = True,
    manual: bool = False,
) -> IngestStats:
    adapters = adapters or ADAPTERS
    today = today or date.today()
    now = _now()
    total = IngestStats()
    query = select(PipelineBoard).where(PipelineBoard.active.is_(True))
    if ats:
        query = query.where(PipelineBoard.ats == ats)
    boards = (await db.execute(query.order_by(PipelineBoard.id))).scalars().all()
    # Company boards first, so the employer's own posting wins over an aggregator copy.
    boards = sorted(boards, key=lambda b: (is_aggregator(b.ats), b.id))
    open_keys = await _open_keys(db, today)
    for board in boards:
        adapter = adapters.get(board.ats)
        if adapter is None:
            continue
        info = SOURCES.get(board.ats)
        if info and info.manual_only and ats != board.ats:
            continue  # paid / rate-limited: only fetched on request
        if not _due(board, now, force, manual):
            total.skipped_boards += 1
            continue
        try:
            result = await adapter(board.slug, board.company)
        except BoardNotFound:
            board.active = False
            result = BoardResult([], complete=False, error="board not found (switched off)")
        except Exception as exc:  # network, bad JSON: skip the board, never close its jobs
            logger.warning("Board %s/%s failed: %s", board.ats, board.slug, exc)
            result = BoardResult([], complete=False, error=f"{type(exc).__name__}: {exc}")
        total.add(
            await ingest_board(
                db,
                board,
                result,
                embed=embed,
                today=today,
                max_age_days=settings.pipeline_max_age_days,
                close_after=settings.pipeline_close_after_misses,
                open_keys=open_keys,
            )
        )
        await db.commit()
    return total
