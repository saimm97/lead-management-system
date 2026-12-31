"""Shared types and HTTP helpers for job source adapters (company ATS boards and remote job aggregators)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Awaitable, Callable

import httpx

JsonFetch = Callable[[str], Awaitable[Any]]
TextFetch = Callable[[str], Awaitable[str]]
USER_AGENT = "LeadPro-JobPipeline/2.0 (+public job boards and open job APIs only)"


@dataclass
class NormalizedJob:
    ats: str
    external_id: str
    company: str
    title: str
    url: str
    location: str = ""
    workplace_type: str | None = None  # remote | hybrid | onsite | None when the source does not say
    is_remote: bool | None = None
    posted_at: date | None = None
    posted_is_proxy: bool = False  # True when only an "updated" date is available
    description: str = ""
    secondary_locations: list[str] = field(default_factory=list)
    country_codes: list[str] = field(default_factory=list)
    compensation: str | None = None
    expires_at: date | None = None  # when the source publishes its own expiry date
    links: list[str] = field(default_factory=list)  # company job-board links found in the posting (board discovery)
    applicants: int | None = None  # applicant count when the source shows it (LinkedIn via Bright Data)
    publisher: str | None = None  # the site a meta-search result came from (e.g. "LinkedIn" via JSearch)


@dataclass
class BoardResult:
    """`complete` is True only when the whole board was read. Partial reads never close jobs.

    `can_close` is False for sources that only return the newest N postings (aggregators): a job that is
    missing from such a response may still be open, so it is closed by the link check or by age instead.
    """

    jobs: list[NormalizedJob]
    complete: bool = True
    error: str | None = None
    can_close: bool = True


class BoardNotFound(Exception):
    """The board slug does not exist (HTTP 404). The board is deactivated."""


def _client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT})


async def http_json(url: str, timeout: float = 30) -> Any:
    async with _client(timeout) as client:
        response = await client.get(url, headers={"Accept": "application/json"})
    if response.status_code == 404:
        raise BoardNotFound(url)
    response.raise_for_status()
    return response.json()


async def http_text(url: str, timeout: float = 30) -> str:
    async with _client(timeout) as client:
        response = await client.get(url)
    if response.status_code == 404:
        raise BoardNotFound(url)
    response.raise_for_status()
    return response.text


def ms_to_date(value: object) -> date | None:
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=timezone.utc).date()  # type: ignore[arg-type]
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def epoch_to_date(value: object) -> date | None:
    """Unix seconds (or milliseconds, detected by size) to a UTC date."""
    try:
        number = int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number > 10_000_000_000:
        number //= 1000
    try:
        return datetime.fromtimestamp(number, tz=timezone.utc).date()
    except (OSError, OverflowError, ValueError):
        return None


def iso_to_date(value: object) -> date | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    if text.endswith(" UTC"):
        text = text[:-4] + "+00:00"
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        try:
            return date.fromisoformat(text[:10])
        except ValueError:
            return None


def rfc822_to_date(value: object) -> date | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(str(value)).date()
    except (TypeError, ValueError, IndexError):
        return None


def salary_text(low: object, high: object, currency: object = "", period: object = "") -> str | None:
    def num(value: object) -> int:
        try:
            return int(float(value))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0

    lo, hi = num(low), num(high)
    if lo <= 0 and hi <= 0:
        return None
    span = f"{lo:,}-{hi:,}" if lo and hi and lo != hi else f"{max(lo, hi):,}"
    return " ".join(part for part in (str(currency or "").strip(), span, str(period or "").strip()) if part)[:200]


# Company job boards linked from a posting: (ats, slug). Used to discover new companies from aggregator posts.
_BOARD_LINKS = (
    ("greenhouse", re.compile(r"(?:boards|job-boards)\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_-]{2,60})", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co/([a-z0-9_.-]{2,60})", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]{2,60})", re.I)),
    ("workable", re.compile(r"apply\.workable\.com/([a-z0-9_-]{2,60})", re.I)),
    ("recruitee", re.compile(r"https?://([a-z0-9-]{2,60})\.recruitee\.com", re.I)),
)
_NOT_A_SLUG = {"embed", "api", "v1", "j", "jobs", "careers", "job", "apply", "www", "app", "posting-api", "boards"}


def board_links(*texts: object) -> list[tuple[str, str]]:
    """(ats, slug) pairs for company job boards mentioned in raw posting HTML or text."""
    found: list[tuple[str, str]] = []
    for text in texts:
        for ats, pattern in _BOARD_LINKS:
            for match in pattern.finditer(str(text or "")):
                slug = match.group(1).strip("./").lower() if ats != "ashby" else match.group(1).strip("./")
                if slug.lower() in _NOT_A_SLUG or (ats, slug) in found:
                    continue
                found.append((ats, slug))
    return found


def link_keys(*texts: object) -> list[str]:
    """board_links as "ats:slug" strings, the form NormalizedJob.links stores."""
    return [f"{ats}:{slug}" for ats, slug in board_links(*texts)]
