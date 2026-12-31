"""Working Nomads public feed: GET https://www.workingnomads.com/api/exposed_jobs/ (remote jobs, newest first).

Only the Development category is kept. `location` lists the regions candidates may live in (e.g. "USA, Europe").
"""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date, link_keys
from app.pipeline.tech import html_to_text

ATS = "workingnomads"
URL = "https://www.workingnomads.com/api/exposed_jobs/"


def parse(payload: list, category: str = "Development") -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in payload or []:
        if not isinstance(item, dict) or not item.get("url") or not item.get("title"):
            continue
        if category and str(item.get("category_name") or "").lower() != category.lower():
            continue
        place = " ".join(str(item.get("location") or "").split())
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item["url"]).rstrip("/").rsplit("/", 1)[-1][:100],
                company=str(item.get("company_name") or "").strip() or "Unknown",
                title=str(item["title"]).strip(),
                url=str(item["url"]),
                location=f"Remote - {place}" if place else "Remote",
                workplace_type="remote",
                is_remote=True,
                posted_at=iso_to_date(item.get("pub_date")),
                description=html_to_text(item.get("description")),
                links=link_keys(item.get("description")),
                secondary_locations=[p.strip() for p in place.split(",") if p.strip()],
            )
        )
    return jobs


async def fetch(slug: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(URL)
    if not isinstance(payload, list):
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(payload, category=slug or "Development"), can_close=False)
