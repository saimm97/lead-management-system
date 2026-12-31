"""RemoteOK public API: GET https://remoteok.com/api?tag={tag}. Remote-only jobs, newest ~100.

Terms: link back to the RemoteOK job URL and credit RemoteOK as the source (we store and show their URL).
"""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, epoch_to_date, http_json, iso_to_date, salary_text, link_keys
from app.pipeline.tech import html_to_text

ATS = "remoteok"


def url_for(tag: str) -> str:
    return f"https://remoteok.com/api?tag={tag}" if tag and tag != "all" else "https://remoteok.com/api"


def parse(payload: list) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in payload or []:
        if not isinstance(item, dict) or not item.get("id") or not item.get("position") or not item.get("url"):
            continue  # the first element is the legal notice
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item["id"]),
                company=str(item.get("company") or "").strip() or "Unknown",
                title=str(item["position"]).strip(),
                url=str(item["url"]),
                location=str(item.get("location") or "").strip(),
                workplace_type="remote",
                is_remote=True,
                posted_at=iso_to_date(item.get("date")) or epoch_to_date(item.get("epoch")),
                description=html_to_text(item.get("description")),
                links=link_keys(item.get("description"), item.get("apply_url")),
                compensation=salary_text(item.get("salary_min"), item.get("salary_max"), "USD", "per year"),
            )
        )
    return jobs


async def fetch(tag: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(url_for(tag))
    if not isinstance(payload, list):
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(payload), can_close=False)
