"""Jobicy public API: remote jobs filtered by region and industry.

GET https://jobicy.com/api/jobs?count=100&geo={geo}&industry={industry}
Slug format "geo:industry", e.g. "usa:engineering". Terms: credit Jobicy and link to the original job URL.
"""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date, salary_text, link_keys
from app.pipeline.tech import html_to_text

ATS = "jobicy"


def url_for(slug: str) -> str:
    geo, _, industry = (slug or "usa:engineering").partition(":")
    url = f"https://jobicy.com/api/jobs?count=100&geo={geo or 'usa'}"
    return f"{url}&industry={industry}" if industry else url


def parse(payload: dict) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in (payload or {}).get("jobs") or []:
        if not isinstance(item, dict) or not item.get("url") or not item.get("jobTitle"):
            continue
        geo = " ".join(str(item.get("jobGeo") or "").split())
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("id")),
                company=str(item.get("companyName") or "").strip() or "Unknown",
                title=html_to_text(item["jobTitle"]),
                url=str(item["url"]),
                location=f"Remote - {geo}" if geo else "Remote",
                workplace_type="remote",
                is_remote=True,
                posted_at=iso_to_date(item.get("pubDate")),
                expires_at=iso_to_date(item.get("expiryDate")),
                description=html_to_text(item.get("jobDescription") or item.get("jobExcerpt")),
                links=link_keys(item.get("jobDescription")),
                compensation=salary_text(item.get("salaryMin"), item.get("salaryMax"), item.get("salaryCurrency"), item.get("salaryPeriod")),
            )
        )
    return jobs


async def fetch(slug: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(url_for(slug))
    if not isinstance(payload, dict) or "jobs" not in payload:
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(payload), can_close=False)
