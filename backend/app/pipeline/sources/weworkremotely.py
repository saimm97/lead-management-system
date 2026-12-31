"""We Work Remotely category RSS feeds: GET https://weworkremotely.com/categories/{slug}.rss.

Item title is "Company: Job title"; <region> says who may apply (e.g. "USA Only", "Anywhere in the World").
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

from app.pipeline.sources.base import BoardResult, NormalizedJob, TextFetch, http_text, rfc822_to_date, link_keys
from app.pipeline.tech import html_to_text

ATS = "weworkremotely"


def url_for(slug: str) -> str:
    return f"https://weworkremotely.com/categories/{slug}.rss"


def _text(node: ET.Element, tag: str) -> str:
    child = node.find(tag)
    return (child.text or "").strip() if child is not None and child.text else ""


def parse(xml_text: str) -> list[NormalizedJob]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    jobs: list[NormalizedJob] = []
    for item in root.iter("item"):
        link = _text(item, "link") or _text(item, "guid")
        raw_title = _text(item, "title")
        if not link or not raw_title:
            continue
        company, sep, title = raw_title.partition(":")
        if not sep:
            company, title = "Unknown", raw_title
        region = _text(item, "region")
        jobs.append(
            NormalizedJob(
                ats=ATS,
                external_id=(_text(item, "guid") or link)[:100],
                company=company.strip() or "Unknown",
                title=title.strip(),
                url=link,
                location=f"Remote - {region}" if region else "Remote",
                workplace_type="remote",
                is_remote=True,
                posted_at=rfc822_to_date(_text(item, "pubDate")),
                description=html_to_text(_text(item, "description")),
                links=link_keys(_text(item, "description")),
            )
        )
    return jobs


async def fetch(slug: str, company: str | None = None, get: TextFetch = http_text) -> BoardResult:
    text = await get(url_for(slug))
    if not isinstance(text, str) or "<rss" not in text[:500].lower() and "<item" not in text.lower():
        return BoardResult([], complete=False, error="unexpected payload")
    return BoardResult(parse(text), can_close=False)
