"""Adzuna job search API (free developer key): https://developer.adzuna.com/docs/search

Needs ADZUNA_APP_ID and ADZUNA_APP_KEY. Slug is the search phrase, e.g. "remote software engineer".
Adzuna returns a description snippet only, so these jobs score lower on detail than ATS postings.
The free tier allows about 1,000 calls a month, so the source runs every 4 hours, 5 pages at a time.
"""

from __future__ import annotations

from urllib.parse import quote_plus

from app.core.config import settings
from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date, salary_text
from app.pipeline.tech import html_to_text

ATS = "adzuna"
PAGES = 5


def url_for(phrase: str, page: int) -> str:
    return (
        f"https://api.adzuna.com/v1/api/jobs/us/search/{page}?app_id={settings.adzuna_app_id}&app_key={settings.adzuna_app_key}"
        f"&results_per_page=50&max_days_old=7&sort_by=date&what={quote_plus(phrase or 'remote software engineer')}"
        "&content-type=application/json"
    )


def parse(payload: dict) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in (payload or {}).get("results") or []:
        if not isinstance(item, dict) or not item.get("redirect_url") or not item.get("title"):
            continue
        place = str((item.get("location") or {}).get("display_name") or "").strip()
        title = html_to_text(item["title"])
        description = html_to_text(item.get("description"))
        remote = "remote" in f"{title} {description} {place}".lower()
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("id"))[:100],
                company=str((item.get("company") or {}).get("display_name") or "").strip() or "Unknown",
                title=title,
                url=str(item["redirect_url"]),
                location=(f"Remote - {place}" if remote else place) or "",
                workplace_type="remote" if remote else None,
                is_remote=True if remote else None,
                posted_at=iso_to_date(item.get("created")),
                description=description,
                country_codes=["US"],
                compensation=salary_text(item.get("salary_min"), item.get("salary_max"), "USD", "per year"),
            )
        )
    return jobs


async def fetch(phrase: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    if not (settings.adzuna_app_id and settings.adzuna_app_key):
        return BoardResult([], complete=False, error="ADZUNA_APP_ID / ADZUNA_APP_KEY not set")
    found: list[NormalizedJob] = []
    for page in range(1, PAGES + 1):
        payload = await get(url_for(phrase, page))
        if not isinstance(payload, dict) or "results" not in payload:
            break
        batch = parse(payload)
        found.extend(batch)
        if len(payload.get("results") or []) < 50:
            break
    return BoardResult(found, can_close=False)
