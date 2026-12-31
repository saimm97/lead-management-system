"""Live data checks for the AI pipeline: rules every open job must meet. Shown on the AI Pipeline page.

Each check returns pass/fail, how many open jobs break it, and a few example job ids. A healthy pipeline
passes all of them; any failure points at a rule to fix before trusting the lead list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_pipeline import AiPipelineJob, PipelineBoard
from app.pipeline.quality import not_a_lead
from app.pipeline.sources import AGGREGATOR_KIND, SOURCES
from app.pipeline.us_eligibility import classify
from app.services.ai_pipeline import is_technical_job

ELIGIBLE_SCOPES = {"us", "us_canada", "americas", "worldwide", "remote_unspecified", "europe_us"}
_EXPLICIT_WORLDWIDE = re.compile(r"\b(worldwide|anywhere|global|all countries|any country|international)\b", re.I)


@dataclass
class Check:
    id: str
    title: str
    passed: bool
    failing: int
    total: int
    examples: list[int] = field(default_factory=list)
    detail: str = ""


def _check(id_: str, title: str, jobs: list[AiPipelineJob], bad: list[AiPipelineJob], detail: str = "") -> Check:
    return Check(id_, title, not bad, len(bad), len(jobs), [j.id for j in bad[:8]], detail)


async def run_checks(db: AsyncSession, today: date | None = None) -> list[Check]:
    today = today or date.today()
    jobs = (
        await db.execute(
            select(AiPipelineJob).where(
                AiPipelineJob.closed_at.is_(None),
                or_(AiPipelineJob.expires_at.is_(None), AiPipelineJob.expires_at >= today),
            )
        )
    ).scalars().all()
    cutoff = today - timedelta(days=settings.pipeline_max_age_days)
    aggregators = {key for key, info in SOURCES.items() if info.kind == AGGREGATOR_KIND}
    checks: list[Check] = []

    checks.append(_check("fresh", f"Posted within the last {settings.pipeline_max_age_days} days", jobs,
                         [j for j in jobs if j.posted_at is None or j.posted_at < cutoff]))
    checks.append(_check("not_expired", "No expired job is listed", jobs,
                         [j for j in jobs if j.expires_at is not None and j.expires_at < today]))
    checks.append(_check("scope", "Every job says who can apply (a US-eligible scope)", jobs,
                         [j for j in jobs if j.scope not in ELIGIBLE_SCOPES]))

    def location_ok(job: AiPipelineJob) -> bool:
        # Aggregator jobs are remote by definition; company-board rows were checked with their workplace type.
        wtype = "remote" if job.ats in aggregators else ("remote" if job.scope else None)
        return classify(job.location or "", workplace_type=wtype, title=job.title or "",
                        description=job.description or job.excerpt or "").eligible

    checks.append(_check("us_eligible", "Location and description allow someone living in the US", jobs,
                         [j for j in jobs if not location_ok(j)],
                         "Re-runs the remote-US rules on the stored location and description."))
    checks.append(_check("worldwide_explicit", "Jobs labelled Worldwide say worldwide/anywhere/global", jobs,
                         [j for j in jobs if j.scope == "worldwide" and not _EXPLICIT_WORLDWIDE.search(j.location or "")]))
    checks.append(_check("software_role", "Software engineering role, not an internship, executive role or gig", jobs,
                         [j for j in jobs if not is_technical_job(j.title or "")
                          or not_a_lead(j.title or "", j.company or "", j.description or j.excerpt or "")]))
    seen: dict[str, AiPipelineJob] = {}
    dups: list[AiPipelineJob] = []
    for job in sorted(jobs, key=lambda j: j.id):
        key = re.sub(r"[^a-z0-9]+", "", f"{job.company}|{job.title}".lower())
        if key in seen:
            dups.append(job)
        else:
            seen[key] = job
    checks.append(_check("no_duplicates", "Each job is listed once (same company and title)", jobs, dups))
    checks.append(_check("scored", "Every job has a lead quality score", jobs, [j for j in jobs if j.quality is None]))
    checks.append(_check("has_description", "Every job has a description to read", jobs,
                         [j for j in jobs if len(j.description or j.excerpt or "") < 200]))

    stale = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=max(48, settings.pipeline_link_recheck_hours * 2))
    checkable = [j for j in jobs if j.ats in aggregators and SOURCES[j.ats].link_check]
    unchecked = [j for j in checkable if j.link_checked_at is None or j.link_checked_at < stale]
    checks.append(Check("links_checked", "Job-site links were opened in the last 48 hours", len(unchecked) <= len(checkable) * 0.2,
                        len(unchecked), len(checkable), [j.id for j in unchecked[:8]],
                        "Passes when at least 80% were checked; the link check opens a batch every run."))

    boards = (await db.execute(select(PipelineBoard).where(PipelineBoard.active.is_(True)))).scalars().all()
    failing = [b for b in boards if b.consecutive_failures >= 3]
    checks.append(Check("sources_healthy", "No active source has failed 3 runs in a row", not failing, len(failing), len(boards),
                        [b.id for b in failing[:8]], ", ".join(f"{b.ats}/{b.slug}" for b in failing[:8])))
    return checks
