"""Workable public widget API: GET https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true."""

from __future__ import annotations

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date
from app.pipeline.tech import html_to_text

ATS = "workable"


def url_for(slug: str) -> str:
    return f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"


def _place(loc: dict) -> str:
    return ", ".join(str(loc.get(k)).strip() for k in ("city", "region", "country") if loc.get(k))


def parse(slug: str, payload: dict, company: str | None = None) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    name = company or str((payload or {}).get("name") or slug)
    for item in (payload or {}).get("jobs") or []:
        if not isinstance(item, dict) or not item.get("url") or not item.get("title"):
            continue
        locations = [loc for loc in (item.get("locations") or []) if isinstance(loc, dict) and not loc.get("hidden")]
        places = [p for p in (_place(loc) for loc in locations) if p]
        primary = places[0] if places else _place(item)
        remote = item.get("telecommuting")
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("shortcode") or item["url"])[:100],
                company=name,
                title=str(item["title"]).strip(),
                url=str(item.get("shortlink") or item["url"]),
                location=(f"Remote - {primary}" if remote else primary) or ("Remote" if remote else ""),
                workplace_type="remote" if remote is True else None,
                is_remote=remote if isinstance(remote, bool) else None,
                posted_at=iso_to_date(item.get("published_on") or item.get("created_at")),
                description=html_to_text(item.get("description")),
                secondary_locations=places[1:],
                country_codes=[str(loc["countryCode"]) for loc in locations if loc.get("countryCode")],
            )
        )
    return jobs


async def fetch(slug: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    payload = await get(url_for(slug))
    if not isinstance(payload, dict) or "jobs" not in payload:
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(slug, payload, company))
