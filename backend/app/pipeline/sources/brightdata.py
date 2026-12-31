"""Bright Data Scraper API: LinkedIn, Indeed and Glassdoor job listings found by keyword.

  POST https://api.brightdata.com/datasets/v3/trigger?dataset_id=...&type=discover_new&discover_by=keyword
       body {"input": [...], "limit_per_input": N, "limit_multiple_results": M}   ->  {"snapshot_id": "sd_..."}
  GET  /datasets/v3/progress/{snapshot_id}   status: starting | running | ready | failed | canceled
  GET  /datasets/v3/snapshot/{snapshot_id}?format=json   (202 while it is still being built)

Every delivered record costs one credit (free tier: 5,000 a month), whether or not our filters keep it.
So the inputs ask Bright Data for remote US jobs from the last day only, and every request carries a hard
cap (limit_per_input / limit_multiple_results). The budget itself lives in app.pipeline.brightdata_quota.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable

import httpx

from app.core.config import settings
from app.pipeline.sources.base import NormalizedJob, iso_to_date, link_keys

API = "https://api.brightdata.com/datasets/v3"
ATS = "brightdata"


@dataclass(frozen=True)
class Dataset:
    key: str  # linkedin | indeed | glassdoor
    label: str
    dataset_id: str
    queries: tuple[str, ...]
    share: float  # part of each run's records
    make_input: Callable[[str], dict]


def _linkedin_input(keyword: str) -> dict:
    return {
        "keyword": keyword, "location": "United States", "country": "US", "time_range": "Past 24 hours",
        "remote": "Remote", "job_type": "", "experience_level": "", "company": "", "selective_search": True,
    }


def _indeed_input(keyword: str) -> dict:
    return {"country": "US", "domain": "indeed.com", "keyword_search": keyword, "location": "Remote",
            "date_posted": "Last 24 hours", "posted_by": ""}


def _glassdoor_input(keyword: str) -> dict:
    return {"keyword": keyword, "location": "Remote", "country": "US", "date_posted": "Last day"}


ENGINEERING = (
    "software engineer", "python developer", "full stack engineer", "backend engineer",
    "react developer", "machine learning engineer", "AI engineer", "data engineer", "devops engineer",
    "frontend engineer", "node.js developer", "platform engineer",
)

DATASETS: dict[str, Dataset] = {
    "linkedin": Dataset("linkedin", "LinkedIn", "gd_lpfll7v5hcqtkxl6l", ENGINEERING, 0.7, _linkedin_input),
    "indeed": Dataset("indeed", "Indeed", "gd_l4dx9j9sscpvs7no2", tuple(f"remote {q}" for q in ENGINEERING), 0.2, _indeed_input),
    "glassdoor": Dataset("glassdoor", "Glassdoor", "gd_lpfbbndm1xnopbrcr0", ENGINEERING, 0.1, _glassdoor_input),
}


class BrightDataError(Exception):
    pass


async def fetch(slug: str, company: str):  # pragma: no cover - never on the hourly schedule
    raise BrightDataError("Bright Data runs through app.pipeline.brightdata_quota, not the hourly board loop")


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.brightdata_api_key}", "Content-Type": "application/json"}


async def trigger(dataset: Dataset, keywords: list[str], per_query: int, total: int) -> str:
    body = {"input": [dataset.make_input(k) for k in keywords], "limit_per_input": per_query, "limit_multiple_results": total}
    params = {"dataset_id": dataset.dataset_id, "type": "discover_new", "discover_by": "keyword", "include_errors": "true",
              "limit_per_input": per_query, "limit_multiple_results": total}
    async with httpx.AsyncClient(timeout=60) as client:
        response = await client.post(f"{API}/trigger", params=params, json=body, headers=_headers())
    if response.status_code != 200:
        raise BrightDataError(f"trigger {dataset.key}: HTTP {response.status_code} {response.text[:300]}")
    snapshot = response.json().get("snapshot_id")
    if not snapshot:
        raise BrightDataError(f"trigger {dataset.key}: no snapshot_id in {response.text[:200]}")
    return snapshot


async def progress(snapshot: str) -> dict:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(f"{API}/progress/{snapshot}", headers=_headers())
    if response.status_code != 200:
        raise BrightDataError(f"progress: HTTP {response.status_code} {response.text[:200]}")
    return response.json()


async def download(snapshot: str) -> list[dict] | None:
    """The records, or None while the snapshot is still being built."""
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.get(f"{API}/snapshot/{snapshot}", params={"format": "json"}, headers=_headers())
    if response.status_code in (202, 409):
        return None
    if response.status_code == 400 and "empty" in response.text.lower():
        return []
    if response.status_code != 200:
        raise BrightDataError(f"download: HTTP {response.status_code} {response.text[:200]}")
    data = response.json()
    return data if isinstance(data, list) else data.get("data") or []


# ---- parsing -----------------------------------------------------------------------------------------

# LinkedIn's "Remote" search filter is requested, but its results only carry a city (often the office the
# role reports to). A job is treated as remote only when the posting itself says so.
_SAYS_REMOTE = re.compile(
    r"\b(remote|work from home|work-from-home|wfh|telecommut\w*|distributed (team|company)|work from anywhere|"
    r"home[- ]based|virtual (role|position))\b",
    re.I,
)
_SAYS_NOT_REMOTE = re.compile(r"\b(hybrid|on-?site only|in-office|in office \d|\d days? (a|per) week in (the )?office|not (a )?remote)\b", re.I)


def remote_confirmed(title: str, location: str, description: str) -> bool:
    text = f"{title} {location} {description}"
    return bool(_SAYS_REMOTE.search(text)) and not _SAYS_NOT_REMOTE.search(f"{title} {location}")


_AGO = re.compile(r"(\d+)\s*(minute|hour|day|week|month)s?\s*ago", re.I)


def _posted(record: dict, today: date) -> date | None:
    for key in ("job_posted_date", "date_posted_parsed", "date_posted", "job_posted_time", "posted_date"):
        value = record.get(key)
        if not value:
            continue
        parsed = iso_to_date(value)
        if parsed:
            return parsed
        match = _AGO.search(str(value))
        if match:
            n, unit = int(match.group(1)), match.group(2).lower()
            days = {"minute": 0, "hour": 0, "day": n, "week": 7 * n, "month": 30 * n}[unit]
            return today - timedelta(days=days)
        if re.search(r"just posted|today|new", str(value), re.I):
            return today
    return None


def _first(record: dict, *keys: str) -> str:
    for key in keys:
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and value:
            return str(value)
    return ""


def _salary(record: dict) -> str | None:
    text = _first(record, "job_base_pay_range", "salary_formatted", "pay_range_glassdoor_est", "salary", "base_salary_text")
    if text:
        return text[:120]
    base = record.get("base_salary")
    if isinstance(base, dict) and (base.get("min_amount") or base.get("max_amount")):
        low, high = base.get("min_amount"), base.get("max_amount")
        unit = (base.get("payment_period") or "").lower()
        return f"{base.get('currency') or '$'}{low or ''}–{high or ''} {unit}".strip()
    return None


def _applicants(record: dict) -> int | None:
    value = record.get("job_num_applicants")
    if isinstance(value, (int, float)):
        return int(value)
    match = re.search(r"(\d[\d,]*)", str(value or ""))
    return int(match.group(1).replace(",", "")) if match else None


def parse(dataset: Dataset, records: list[dict], today: date | None = None) -> tuple[list[NormalizedJob], int]:
    """(jobs, error_records). Error rows (include_errors) and rows without title/url are skipped."""
    today = today or date.today()
    jobs: list[NormalizedJob] = []
    errors = 0
    for record in records:
        if not isinstance(record, dict) or record.get("error") or record.get("error_code"):
            errors += 1
            continue
        title = _first(record, "job_title", "title")
        url = _first(record, "url", "job_url", "job_link")
        company = _first(record, "company_name", "company", "employer_name")
        if not title or not url:
            errors += 1
            continue
        description = _first(record, "job_description_formatted", "description", "job_description", "description_text",
                             "job_overview", "job_summary")
        location = _first(record, "job_location", "location", "job_location_text")
        remote_flag = record.get("is_remote") if isinstance(record.get("is_remote"), bool) else None
        remote_text = " ".join(str(record.get(k) or "") for k in ("job_location", "location", "job_type", "work_setting", "remote", "job_workplace_type"))
        remote = remote_flag if remote_flag is not None else (True if re.search(r"remote", remote_text, re.I) else None)
        if remote is not False and remote_confirmed(title, location, description):
            remote = True
        elif remote is True and not remote_confirmed(title, location, description):
            remote = None  # a flag alone is not enough; the posting must say it is remote
        place = location or "United States"
        if re.fullmatch(r"(?i)\s*(remote|anywhere|united states|us|usa)?\s*", place):
            place = "United States"
        apply = _first(record, "apply_link", "job_application_link", "apply_url")
        best = apply if apply and re.search(r"greenhouse|lever\.co|ashbyhq|workable|recruitee|myworkdayjobs|smartrecruiters", apply, re.I) else url
        external = _first(record, "job_posting_id", "jobid", "job_id", "job_posting_id_glassdoor") or url
        if record.get("application_availability") is False:
            continue  # LinkedIn says the job no longer accepts applications
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=f"{dataset.key}:{external}"[:100],
                company=company or "Unknown",
                title=title,
                url=best,
                location=f"Remote - {place}" if remote else place,
                workplace_type="remote" if remote else None,
                is_remote=remote,
                # Glassdoor rows carry no date; the search asks for the last day only, so today is used (marked as a proxy).
                posted_at=_posted(record, today) or (today if dataset.key == "glassdoor" else None),
                posted_is_proxy=_posted(record, today) is None,
                description=description,
                country_codes=[_first(record, "country_code", "country") or "US"][:1],
                compensation=_salary(record),
                links=link_keys(apply, description),
                applicants=_applicants(record),
                publisher=dataset.label,
            )
        )
    return jobs, errors
