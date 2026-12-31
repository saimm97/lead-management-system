"""Himalayas public search API: remote jobs open to US residents (or worldwide), newest first.

GET https://himalayas.app/jobs/api/search?country=US&worldwide=true&sort=recent&page={n}
Pages are read until postings get older than the pipeline age cap or the page limit is reached.
"""

from __future__ import annotations

from datetime import date

from app.core.config import settings
from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, epoch_to_date, http_json, salary_text, link_keys
from app.pipeline.tech import html_to_text

ATS = "himalayas"


def url_for(slug: str, page: int = 1) -> str:
    country = (slug or "us").upper()
    return f"https://himalayas.app/jobs/api/search?country={country}&worldwide=true&sort=recent&page={page}"


def parse(payload: dict) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in (payload or {}).get("jobs") or []:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        url = item.get("applicationLink") or item.get("guid")
        if not url:
            continue
        places = [str(p).strip() for p in (item.get("locationRestrictions") or []) if str(p).strip()]
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("guid") or url)[:100],
                company=str(item.get("companyName") or "").strip() or "Unknown",
                title=str(item["title"]).strip(),
                url=str(url),
                location=("Remote - " + ", ".join(places)) if places else "Remote - Worldwide",
                workplace_type="remote",
                is_remote=True,
                posted_at=epoch_to_date(item.get("pubDate")),
                expires_at=epoch_to_date(item.get("expiryDate")),
                description=html_to_text(item.get("description") or item.get("excerpt")),
                links=link_keys(item.get("description")),
                secondary_locations=places,
                compensation=salary_text(item.get("minSalary"), item.get("maxSalary"), item.get("currency"), item.get("salaryPeriod")),
            )
        )
    return jobs


async def fetch(slug: str, company: str | None = None, get: JsonFetch = http_json, today: date | None = None) -> BoardResult:
    today = today or date.today()
    limit_days = settings.pipeline_max_age_days
    found: list[NormalizedJob] = []
    for page in range(1, max(1, settings.pipeline_aggregator_max_pages) + 1):
        try:
            payload = await get(url_for(slug, page))
        except Exception as exc:  # keep what we already read; never close on a partial read
            if found:
                return BoardResult(found, complete=False, error=f"page {page}: {type(exc).__name__}", can_close=False)
            raise
        if not isinstance(payload, dict) or "jobs" not in payload:
            return BoardResult(found, complete=False, error="unexpected payload", can_close=False)
        batch = parse(payload)
        found.extend(batch)
        dated = [job.posted_at for job in batch if job.posted_at]
        if not batch or (dated and (today - min(dated)).days > limit_days):
            break
    return BoardResult(found, can_close=False)
