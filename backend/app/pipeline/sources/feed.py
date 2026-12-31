"""A custom JSON job feed (JOB_FEED_URL). The board slug is the feed URL.

Accepts a list of jobs, or {"jobs": [...]} / {"data": [...]}. Field names follow common public feeds.
Jobs without a real publication date are rejected later (we never invent a "today" date).
"""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date
from app.pipeline.tech import html_to_text

ATS = "feed"


def parse(payload: object) -> list[NormalizedJob]:
    items = payload
    if isinstance(payload, dict):
        items = payload.get("jobs", payload.get("data", []))
    jobs: list[NormalizedJob] = []
    for raw in items if isinstance(items, list) else []:
        if not isinstance(raw, dict):
            continue
        url = str(raw.get("url") or raw.get("link") or raw.get("absolute_url") or "").strip()
        company = str(raw.get("company") or raw.get("company_name") or raw.get("companyName") or "").strip()
        title = str(raw.get("title") or raw.get("job_title") or "").strip()
        if not url or not company or not title:
            continue
        location = raw.get("candidate_required_location") or raw.get("location") or raw.get("country") or ""
        if isinstance(location, dict):
            location = location.get("name") or ""
        remote = raw.get("remote")
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(raw.get("id") or url)[:100],
                company=company,
                title=html_to_text(title),
                url=url,
                location=str(location).strip(),
                is_remote=remote if isinstance(remote, bool) else None,
                posted_at=iso_to_date(raw.get("posted_at") or raw.get("publication_date") or raw.get("first_published") or raw.get("created_at")),
                expires_at=iso_to_date(raw.get("expires_at")),
                description=html_to_text(raw.get("description") or raw.get("content") or raw.get("excerpt")),
            )
        )
    return jobs


async def fetch(url: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(url)
    if not isinstance(payload, (list, dict)):
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(payload), can_close=False)
