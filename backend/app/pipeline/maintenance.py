"""Keep the job store clean between fetches.

  * revalidate_open_jobs  closes open jobs that are now too old, are not software roles, or (for rows that
                          came in before the source gate existed) fail the remote-US check.
  * check_links           opens posting URLs of jobs whose source cannot tell us when a job closes
                          (aggregators and the custom feed) and closes the ones that are gone (404/410,
                          redirected to a listing page, or a "no longer available" page).
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_pipeline import AiPipelineJob
from app.pipeline.sources import AGGREGATOR_KIND, SOURCES
from app.pipeline.companies import SMALL_TEAM, company_index, company_key, upsert_company
from app.pipeline.quality import ATS_SOURCES, not_a_lead, role_family_with_stack, role_level, score_job
from app.pipeline.us_eligibility import classify
from app.services.ai_pipeline import is_technical_job

logger = logging.getLogger(__name__)

_BROWSER_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"
_DEAD_TEXT = re.compile(
    r"(no longer (available|accepting applications|open|active)|position has been filled|job (has )?expired|"
    r"this job (is|has been) (closed|removed|filled)|job (posting )?(not found|is closed|has closed)|posting (has )?closed|"
    r"listing (has )?expired|this position is no longer|job you('re| are) looking for (is|was|could)|"
    r"no longer (be )?(posted|listed)|has been (taken down|archived))",
    re.I,
)
_CONCURRENCY = 6
_AGGREGATORS = {key for key, info in SOURCES.items() if info.kind == AGGREGATOR_KIND}


@dataclass
class MaintenanceStats:
    revalidated: int = 0
    closed_old: int = 0
    closed_ineligible: int = 0
    closed_not_lead: int = 0
    closed_duplicates: int = 0
    links_checked: int = 0
    links_dead: int = 0
    links_unknown: int = 0


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _close(job: AiPipelineJob, today: date, reason: str) -> None:
    job.closed_at = today
    job.close_reason = reason[:100]
    job.expires_at = today - timedelta(days=1)


def _open_filter(today: date):
    return (
        AiPipelineJob.closed_at.is_(None),
        or_(AiPipelineJob.expires_at.is_(None), AiPipelineJob.expires_at >= today),
    )


async def revalidate_open_jobs(db: AsyncSession, today: date | None = None, stats: MaintenanceStats | None = None) -> MaintenanceStats:
    today = today or date.today()
    stats = stats or MaintenanceStats()
    cutoff = today - timedelta(days=settings.pipeline_max_age_days)
    jobs = (await db.execute(select(AiPipelineJob).where(*_open_filter(today)))).scalars().all()
    for job in jobs:
        job.company_key = company_key(job.company or "")
    open_roles: dict[str, int] = {}
    for job in jobs:
        if job.posted_at is not None and job.posted_at >= cutoff:
            open_roles[job.company_key] = open_roles.get(job.company_key, 0) + 1
    companies = await company_index(db)
    for job in jobs:
        if job.company_key not in companies:
            companies[job.company_key] = await upsert_company(db, job.company or "", "jobs")
    for job in jobs:
        stats.revalidated += 1
        if job.posted_at is None or job.posted_at < cutoff:
            _close(job, today, f"older than {settings.pipeline_max_age_days} days")
            stats.closed_old += 1
            continue
        if not is_technical_job(job.title or ""):
            _close(job, today, "not a software role")
            stats.closed_ineligible += 1
            continue
        aggregator = job.ats in _AGGREGATORS
        if job.board_id is None or aggregator:
            # Rows from before every source went through the remote-US gate, and aggregator rows
            # (always remote, so the location alone decides) are re-checked against the current rules.
            verdict = classify(
                job.location or "",
                workplace_type="remote" if aggregator else None,
                title=job.title or "",
                description=job.description or job.excerpt or "",
            )
            if not verdict.eligible:
                _close(job, today, verdict.reason)
                stats.closed_ineligible += 1
                continue
            job.scope = verdict.scope
        refusal = not_a_lead(job.title or "", job.company or "", job.description or job.excerpt or "")
        if not refusal and job.ats == "brightdata":
            from app.pipeline.sources.brightdata import remote_confirmed

            if not remote_confirmed(job.title or "", "", job.description or job.excerpt or ""):
                refusal = "remote not confirmed in the posting"
        if not refusal and len((job.description or job.excerpt or "").strip()) < 200:
            refusal = "no description"
        if refusal:
            _close(job, today, refusal)
            stats.closed_not_lead += 1
            continue
        # Quality depends on age, so it is recomputed every run.
        technologies = list(job.technologies or [])
        job.role_family = role_family_with_stack(job.title or "", technologies)
        job.role_level = role_level(job.title or "")
        company = companies.get(job.company_key)
        quality = score_job(
            title=job.title or "", company=job.company or "", ats=job.ats, scope=job.scope,
            description=job.description or job.excerpt or "", technologies=technologies, salary=job.salary,
            posted_at=job.posted_at, today=today, open_roles=open_roles.get(job.company_key, 1),
            startup=startup_reason(company, job.ats), publisher=job.publisher, applicants=job.applicants,
        )
        job.quality, job.quality_notes = quality.score, quality.notes
    stats.closed_duplicates = _close_duplicates([j for j in jobs if j.closed_at is None], today)
    await db.commit()
    return stats


def startup_reason(company, ats: str | None) -> str | None:
    """Why a company counts as a startup, or None."""
    if company is not None:
        if company.yc_batch:
            return f"Y Combinator {company.yc_batch}"
        if company.discovered_via == "hn":
            return "hiring on Hacker News"
        if company.team_size and company.team_size < SMALL_TEAM:
            return f"team of {company.team_size}"
        if company.is_startup:
            return "startup directory"
    return None


def _dedupe_key(company: str, title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", f"{company}|{title}".lower())


def _close_duplicates(jobs: list[AiPipelineJob], today: date) -> int:
    """One open row per company + title. The employer's own board wins, then the best quality, then the oldest row."""
    groups: dict[str, list[AiPipelineJob]] = {}
    for job in jobs:
        groups.setdefault(_dedupe_key(job.company or "", job.title or ""), []).append(job)
    closed = 0
    for rows in groups.values():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda j: (j.ats not in ATS_SOURCES, -(j.quality or 0), j.id))
        keep = rows[0]
        for extra in rows[1:]:
            if extra.status == "accepted":
                continue  # already a lead: leave it visible
            _close(extra, today, f"duplicate of job {keep.id}")
            closed += 1
    return closed


def is_dead(original_url: str, status: int, final_url: str, body: str) -> bool:
    if status in (404, 410):
        return True
    if status >= 400:
        return False  # 403/429/5xx: we cannot tell, try again later
    before, after = urlsplit(original_url), urlsplit(final_url)
    if after.netloc and before.netloc.lower().removeprefix("www.") == after.netloc.lower().removeprefix("www."):
        start = [p for p in before.path.split("/") if p]
        end = [p for p in after.path.split("/") if p]
        # Redirected from a job page to the home page or a shorter listing page.
        if len(start) >= 2 and len(end) < len(start) and (not end or start[-1] not in after.path):
            return True
    return bool(_DEAD_TEXT.search(body[:60000]))


async def _probe(client: httpx.AsyncClient, url: str) -> tuple[int, str, str]:
    response = await client.get(url)
    return response.status_code, str(response.url), response.text if "html" in response.headers.get("content-type", "") else ""


async def check_links(
    db: AsyncSession,
    today: date | None = None,
    stats: MaintenanceStats | None = None,
    probe=None,
) -> MaintenanceStats:
    today = today or date.today()
    stats = stats or MaintenanceStats()
    now = _now()
    aggregators = [key for key, info in SOURCES.items() if info.kind == AGGREGATOR_KIND and info.link_check]
    stale = now - timedelta(hours=settings.pipeline_link_recheck_hours)
    jobs = (
        await db.execute(
            select(AiPipelineJob)
            .where(
                *_open_filter(today),
                or_(AiPipelineJob.ats.in_(aggregators), AiPipelineJob.board_id.is_(None)),
                or_(AiPipelineJob.link_checked_at.is_(None), AiPipelineJob.link_checked_at < stale),
            )
            .order_by(AiPipelineJob.link_checked_at.is_not(None), AiPipelineJob.link_checked_at, AiPipelineJob.id)
            .limit(max(0, settings.pipeline_link_check_batch))
        )
    ).scalars().all()
    if not jobs:
        return stats

    gate = asyncio.Semaphore(_CONCURRENCY)

    async def one(client, job: AiPipelineJob):
        async with gate:
            try:
                status, final, body = await (probe(job.url) if probe else _probe(client, job.url))
            except Exception as exc:  # timeouts, TLS, DNS: unknown, not dead
                logger.info("Link check failed for %s: %s", job.url, exc)
                return job, 0, "", ""
            return job, status, final, body

    async with httpx.AsyncClient(timeout=15, follow_redirects=True, headers={"User-Agent": _BROWSER_UA}) as client:
        results = await asyncio.gather(*(one(client, job) for job in jobs))
    for job, status, final, body in results:
        stats.links_checked += 1
        job.link_checked_at = now
        job.link_status = status or None
        if status and is_dead(job.url, status, final, body):
            _close(job, today, "link dead")
            stats.links_dead += 1
        elif not status or status >= 400:
            stats.links_unknown += 1
    await db.commit()
    return stats
