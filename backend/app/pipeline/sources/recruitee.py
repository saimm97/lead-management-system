"""Recruitee public careers API: GET https://{slug}.recruitee.com/api/offers/ (published offers only)."""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date
from app.pipeline.tech import html_to_text

ATS = "recruitee"


def url_for(slug: str) -> str:
    return f"https://{slug}.recruitee.com/api/offers/"


def _workplace(item: dict) -> str | None:
    if item.get("hybrid"):
        return "hybrid"
    if item.get("remote"):
        return "remote"
    if item.get("on_site"):
        return "onsite"
    return None


def parse(slug: str, payload: dict, company: str | None = None) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in (payload or {}).get("offers") or []:
        if not isinstance(item, dict) or not item.get("careers_url") or not item.get("title"):
            continue
        if item.get("status") not in (None, "published"):
            continue
        workplace = _workplace(item)
        place = str(item.get("location") or "").strip()
        others = [
            ", ".join(str(loc.get(k)) for k in ("city", "country") if loc.get(k))
            for loc in (item.get("locations") or [])
            if isinstance(loc, dict)
        ]
        body = "\n".join(html_to_text(item.get(k)) for k in ("description", "requirements") if item.get(k))
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("id")),
                company=company or str(item.get("company_name") or slug),
                title=str(item["title"]).strip(),
                url=str(item["careers_url"]),
                location=(f"Remote - {place}" if workplace == "remote" and place else place) or ("Remote" if workplace == "remote" else ""),
                workplace_type=workplace,
                is_remote=True if workplace == "remote" else (False if workplace in ("hybrid", "onsite") else None),
                posted_at=iso_to_date(item.get("published_at") or item.get("created_at")),
                expires_at=iso_to_date(item.get("close_at")),
                description=body,
                secondary_locations=[o for o in others if o and o != place],
                country_codes=[str(item["country_code"])] if item.get("country_code") else [],
            )
        )
    return jobs


async def fetch(slug: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(url_for(slug))
    if not isinstance(payload, dict) or "offers" not in payload:
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(slug, payload, company))
