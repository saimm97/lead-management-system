"""Remotive public API: GET https://remotive.com/api/remote-jobs?category={category}.

The free API is delayed by 24 hours and asks callers to stay well under a few requests a day, so this
source has a long minimum interval. Terms: link back to the Remotive URL and name Remotive as the source.
"""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date, link_keys
from app.pipeline.tech import html_to_text

ATS = "remotive"


def url_for(category: str) -> str:
    return f"https://remotive.com/api/remote-jobs?category={category}" if category and category != "all" else "https://remotive.com/api/remote-jobs"


def parse(payload: dict) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in (payload or {}).get("jobs") or []:
        if not isinstance(item, dict) or not item.get("url") or not item.get("title"):
            continue
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("id")),
                company=str(item.get("company_name") or "").strip() or "Unknown",
                title=str(item["title"]).strip(),
                url=str(item["url"]),
                location=str(item.get("candidate_required_location") or "").strip(),
                workplace_type="remote",
                is_remote=True,
                posted_at=iso_to_date(item.get("publication_date")),
                description=html_to_text(item.get("description")),
                links=link_keys(item.get("description")),
                compensation=(str(item.get("salary") or "").strip() or None),
            )
        )
    return jobs


async def fetch(category: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(url_for(category))
    if not isinstance(payload, dict) or "jobs" not in payload:
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(payload), can_close=False)
