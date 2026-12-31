"""JSearch (Google for Jobs: LinkedIn, Indeed, Glassdoor, ZipRecruiter and more) through OpenWeb Ninja.

  GET https://api.openwebninja.com/jsearch/search-v2?query=...&country=us&date_posted=3days&work_from_home=true
  header x-api-key: JSEARCH_API_KEY

The free plan allows 200 requests a month, so this source never runs on the hourly schedule. It is fetched
only from the "Fetch from JSearch" button: one request per click, at most one click every few hours (see
app.pipeline.jsearch_quota). Each click searches the next phrase in QUERIES.

Many Google-for-Jobs results are reposts on aggregator sites (BeBee, JobLeads, Jobrapido ...). When a
posting lists a direct apply link (the employer's own site or a known ATS board), that link is used.
"""

from __future__ import annotations

import re
from urllib.parse import quote_plus

import httpx

from app.core.config import settings
from app.pipeline.sources.base import USER_AGENT, BoardResult, NormalizedJob, epoch_to_date, iso_to_date, link_keys, salary_text

ATS = "jsearch"
QUERIES = (
    "remote software engineer in united states",
    "remote python developer in united states",
    "remote full stack developer in united states",
    "remote react developer in united states",
    "remote backend engineer startup in united states",
    "remote machine learning engineer in united states",
    "remote data engineer in united states",
    "remote devops engineer in united states",
)
REPOST_SITES = re.compile(r"bebee|jobleads|jobrapido|talent\.com|jooble|adzuna|simplyhired|careerbuilder|lensa|jobilize|ladders|learn4good|recruit\.net|whatjobs", re.I)
_DIRECT = re.compile(r"greenhouse\.io|lever\.co|ashbyhq\.com|workable\.com|recruitee\.com|myworkdayjobs\.com|smartrecruiters\.com|bamboohr\.com|jobvite\.com|icims\.com", re.I)


def url_for(query: str) -> str:
    return (
        f"{settings.jsearch_url}?query={quote_plus(query)}&country=us&date_posted=3days&work_from_home=true"
    )


async def _get(url: str):
    if settings.jsearch_api_key:
        headers = {"x-api-key": settings.jsearch_api_key, "User-Agent": USER_AGENT}
    else:  # RapidAPI fallback
        headers = {"X-RapidAPI-Key": settings.rapidapi_key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com", "User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.get(url, headers=headers)
    response.raise_for_status()
    return response.json()


def _jobs_from(payload) -> list:
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, dict):
        data = data.get("jobs") or data.get("data") or []
    return data if isinstance(data, list) else []


def best_link(item: dict) -> tuple[str, str]:
    """(url, publisher): a direct employer/ATS apply link when there is one, else the main apply link."""
    options = [o for o in (item.get("apply_options") or []) if isinstance(o, dict) and o.get("apply_link")]
    for option in options:
        if _DIRECT.search(option["apply_link"]):
            return option["apply_link"], option.get("publisher") or "Company site"
    for option in options:
        if option.get("is_direct") or (item.get("employer_website") and str(item.get("employer_website")).split("//")[-1].split("/")[0] in option["apply_link"]):
            return option["apply_link"], option.get("publisher") or "Company site"
    for option in options:
        if not REPOST_SITES.search(str(option.get("publisher") or "")):
            return option["apply_link"], option.get("publisher") or ""
    return str(item.get("job_apply_link") or ""), str(item.get("job_publisher") or "")


def parse(payload) -> list[NormalizedJob]:
    jobs: list[NormalizedJob] = []
    for item in _jobs_from(payload):
        if not isinstance(item, dict) or not item.get("job_title"):
            continue
        url, publisher = best_link(item)
        if not url:
            continue
        place = item.get("job_location") or ", ".join(str(item.get(k)) for k in ("job_city", "job_state", "job_country") if item.get(k))
        # Google for Jobs says "Anywhere" for any remote job; we search with country=us, so a job
        # listed under the US is a US remote job, not an explicitly worldwide one.
        if str(item.get("job_country") or "").upper() in ("US", "USA") and (not place or place.strip().lower() in ("anywhere", "remote", "united states")):
            place = "United States"
        remote = item.get("job_is_remote")
        if isinstance(item.get("work_arrangement"), str) and item["work_arrangement"].lower() in ("remote", "fully remote"):
            remote = True
        links = link_keys(url, *[o.get("apply_link") for o in (item.get("apply_options") or []) if isinstance(o, dict)])
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=str(item.get("job_id") or url)[:100],
                company=str(item.get("employer_name") or "").strip() or "Unknown",
                title=str(item["job_title"]).strip(),
                url=url,
                location=(f"Remote - {place}" if remote and place else place) or ("Remote" if remote else ""),
                workplace_type="remote" if remote is True else None,
                is_remote=remote if isinstance(remote, bool) else None,
                posted_at=iso_to_date(item.get("job_posted_at_datetime_utc")) or epoch_to_date(item.get("job_posted_at_timestamp")),
                description=str(item.get("job_description") or ""),
                country_codes=[str(item["job_country"])] if item.get("job_country") else [],
                compensation=item.get("job_salary_string") or salary_text(item.get("job_min_salary"), item.get("job_max_salary"), "USD", item.get("job_salary_period") or ""),
                links=links,
                publisher=(publisher or str(item.get("job_publisher") or ""))[:100] or None,
            )
        )
    return jobs


async def fetch(query: str, company: str | None = None, get=None) -> BoardResult:
    if not (settings.jsearch_api_key or settings.rapidapi_key):
        return BoardResult([], complete=False, error="JSEARCH_API_KEY not set")
    payload = await (get or _get)(url_for(query or QUERIES[0]))
    if not isinstance(payload, (dict, list)):
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(payload), can_close=False)
