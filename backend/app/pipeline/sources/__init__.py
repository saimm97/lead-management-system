"""Registry of job sources.

Two kinds:
  * ats         one board per company on a public applicant-tracking system (Greenhouse, Lever, ...).
                The board lists every open job, so a job missing from a complete read is closed.
  * aggregator  a remote-job site with an open API or RSS feed. It lists only recent jobs, so missing
                jobs are not closed; the link check and the age cap retire them instead.

`min_interval_minutes` protects upstream sites: a board is not fetched again before that time has passed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.pipeline.sources import (
    adzuna,
    ashby,
    feed,
    greenhouse,
    hackernews,
    himalayas,
    jobicy,
    brightdata,
    jsearch,
    lever,
    recruitee,
    remoteok,
    remotive,
    weworkremotely,
    workable,
    workingnomads,
)

ATS_KIND = "ats"
AGGREGATOR_KIND = "aggregator"


@dataclass(frozen=True)
class SourceInfo:
    key: str
    label: str
    kind: str
    fetch: Callable[..., Awaitable[Any]]
    homepage: str
    api: str
    note: str
    min_interval_minutes: int
    slug_hint: str
    # False when the site blocks automated page checks (HTTP 403); such sources publish expiry dates instead.
    link_check: bool = True
    # True for paid / tightly rate-limited sources fetched only on request (never by the hourly schedule).
    manual_only: bool = False


SOURCES: dict[str, SourceInfo] = {
    s.key: s
    for s in (
        SourceInfo("greenhouse", "Greenhouse", ATS_KIND, greenhouse.fetch, "https://www.greenhouse.com",
                   "https://developers.greenhouse.io/job-board.html", "Public job board API, no key needed.", 45,
                   "Board token, e.g. gitlab (from boards.greenhouse.io/gitlab)"),
        SourceInfo("lever", "Lever", ATS_KIND, lever.fetch, "https://www.lever.co",
                   "https://github.com/lever/postings-api", "Public postings API, no key needed.", 45,
                   "Site name, e.g. plaid (from jobs.lever.co/plaid)"),
        SourceInfo("ashby", "Ashby", ATS_KIND, ashby.fetch, "https://www.ashbyhq.com",
                   "https://developers.ashbyhq.com/docs/public-job-posting-api", "Public job posting API, no key needed.", 45,
                   "Board name, e.g. ramp (from jobs.ashbyhq.com/ramp)"),
        SourceInfo("workable", "Workable", ATS_KIND, workable.fetch, "https://www.workable.com",
                   "https://apply.workable.com/api/v1/widget/accounts/{account}", "Public careers widget API, no key needed.", 45,
                   "Account, e.g. huggingface (from apply.workable.com/huggingface)"),
        SourceInfo("recruitee", "Recruitee", ATS_KIND, recruitee.fetch, "https://recruitee.com",
                   "https://docs.recruitee.com/reference/offers", "Public careers site API, no key needed.", 45,
                   "Subdomain, e.g. acme (from acme.recruitee.com)"),
        SourceInfo("remoteok", "RemoteOK", AGGREGATOR_KIND, remoteok.fetch, "https://remoteok.com",
                   "https://remoteok.com/api", "Open API. Terms: link back to RemoteOK and credit it as the source.", 60,
                   "Tag, e.g. dev, python, react, or all"),
        SourceInfo("himalayas", "Himalayas", AGGREGATOR_KIND, himalayas.fetch, "https://himalayas.app",
                   "https://himalayas.app/api", "Open API, remote jobs filtered to US-eligible or worldwide.", 60,
                   "Country code, e.g. us", link_check=False),
        SourceInfo("jobicy", "Jobicy", AGGREGATOR_KIND, jobicy.fetch, "https://jobicy.com",
                   "https://jobicy.com/jobs-rss-feed", "Open API. Terms: credit Jobicy and link to the original job.", 60,
                   "geo:industry, e.g. usa:engineering", link_check=False),
        SourceInfo("weworkremotely", "We Work Remotely", AGGREGATOR_KIND, weworkremotely.fetch, "https://weworkremotely.com",
                   "https://weworkremotely.com/remote-job-rss-feed", "Public RSS feeds per category.", 60,
                   "Category, e.g. remote-back-end-programming-jobs"),
        SourceInfo("remotive", "Remotive", AGGREGATOR_KIND, remotive.fetch, "https://remotive.com",
                   "https://remotive.com/api-documentation",
                   "Open API, delayed 24h and rate-limited by Remotive, so fetched every 6 hours. Link back required.", 360,
                   "Category, e.g. software-dev"),
        SourceInfo("workingnomads", "Working Nomads", AGGREGATOR_KIND, workingnomads.fetch, "https://www.workingnomads.com",
                   "https://www.workingnomads.com/api/exposed_jobs/", "Public JSON feed of remote jobs; Development category only.", 120,
                   "Category, e.g. Development"),
        SourceInfo("hackernews", "Hacker News: Who is hiring", AGGREGATOR_KIND, hackernews.fetch, "https://news.ycombinator.com",
                   "https://hn.algolia.com/api", "Free Algolia HN API. Monthly thread where startups post jobs directly.", 360,
                   "latest", link_check=False),
        SourceInfo("adzuna", "Adzuna", AGGREGATOR_KIND, adzuna.fetch, "https://www.adzuna.com",
                   "https://developer.adzuna.com", "Free developer key (ADZUNA_APP_ID / ADZUNA_APP_KEY). US job search; snippets only.", 240,
                   "Search phrase, e.g. remote software engineer"),
        SourceInfo("jsearch", "JSearch (LinkedIn, Indeed, Glassdoor)", AGGREGATOR_KIND, jsearch.fetch, "https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch",
                   "https://rapidapi.com/letscrape-6bRBa3QguO5/api/jsearch", "Google for Jobs (LinkedIn, Indeed, Glassdoor, ZipRecruiter ...). Key: JSEARCH_API_KEY. Free plan 200 requests/month, fetched with its own button.", 240,
                   "Search phrase, e.g. python developer", manual_only=True),
        SourceInfo("brightdata", "LinkedIn, Indeed, Glassdoor (Bright Data)", AGGREGATOR_KIND, brightdata.fetch, "https://brightdata.com",
                   "https://docs.brightdata.com/api-reference/scrapers/social-media-apis/linkedin-jobs-discover-by-keyword",
                   "Bright Data Scraper API. Key: BRIGHTDATA_API_KEY. Free tier 5,000 records/month; runs every 8 hours within that budget.", 480,
                   "", link_check=False, manual_only=True),
        SourceInfo("feed", "Custom feed", AGGREGATOR_KIND, feed.fetch, "", "", "Your own JSON feed (JOB_FEED_URL).", 60,
                   "Full feed URL"),
    )
}

ADAPTERS: dict[str, Callable[..., Awaitable[Any]]] = {key: info.fetch for key, info in SOURCES.items()}


def source_label(key: str | None) -> str:
    info = SOURCES.get(key or "")
    return info.label if info else (key or "Unknown").capitalize()


def is_aggregator(key: str | None) -> bool:
    info = SOURCES.get(key or "")
    return bool(info and info.kind == AGGREGATOR_KIND)
