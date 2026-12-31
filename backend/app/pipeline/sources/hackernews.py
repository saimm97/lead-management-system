"""Hacker News "Ask HN: Who is hiring?" monthly thread, read through the free Algolia HN API.

Founders and engineers post one top-level comment per company, starting with a line like
"Acme (YC W24) | Senior Backend Engineer | REMOTE (US) | $150k-$190k". Each comment becomes one job;
the same remote-US, quality and duplicate rules as every other source decide whether it is kept.
"""

from __future__ import annotations

import re

from app.pipeline.sources.base import BoardResult, JsonFetch, NormalizedJob, http_json, iso_to_date, link_keys
from app.pipeline.tech import html_to_text

ATS = "hackernews"
SEARCH = "https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=6"
ITEM = "https://hn.algolia.com/api/v1/items/{id}"

_ROLE = re.compile(
    r"\b(engineer|engineering|developer|programmer|swe|sre|devops|architect|scientist|full[- ]?stack|front[- ]?end|"
    r"back[- ]?end|ml|ai|data|platform|infrastructure|mobile|ios|android|founding)\b",
    re.I,
)
_WHERE = re.compile(r"\b(remote|onsite|on-site|hybrid|in[- ]office|relocation|visa)\b", re.I)
_MONEY = re.compile(r"[$€£]\s?\d|\d+\s?k\b|equity", re.I)
_YC = re.compile(r"\(\s*yc\s*[a-z]?\s*\d{2,4}\s*\)|\byc\s?[swfx]\d{2}\b", re.I)


def _first_line(html: str) -> str:
    head = re.split(r"<p>|\n", html or "", maxsplit=1)[0]
    return html_to_text(head)


def parse_comment(item: dict) -> NormalizedJob | None:
    html = str(item.get("text") or "")
    if not html or item.get("author") is None:
        return None
    line = _first_line(html)
    parts = [p.strip() for p in line.split("|") if p.strip()]
    if len(parts) < 2:
        return None
    company = re.sub(_YC, "", parts[0]).strip(" -–,") or parts[0]
    company = re.sub(r"\s*\((series [a-z]|seed|pre-seed|[^)]*funded[^)]*)\)", "", company, flags=re.I).strip()
    rest = parts[1:]
    roles = [p for p in rest if _ROLE.search(p) and not _WHERE.search(p) and not _MONEY.search(p)]
    where = [p for p in rest if _WHERE.search(p)]
    title = roles[0] if roles else "Engineering roles (see post)"
    location = " ; ".join(where)
    upper = line.upper()
    remote = "REMOTE" in upper
    onsite_only = not remote and bool(re.search(r"\b(ONSITE|ON-SITE|HYBRID|IN[- ]OFFICE)\b", upper))
    return NormalizedJob(
        ats=ATS,
        external_id=str(item.get("id")),
        company=company[:255],
        title=title[:300],
        url=f"https://news.ycombinator.com/item?id={item.get('id')}",
        location=location or ("Remote" if remote else ""),
        workplace_type="remote" if remote else ("onsite" if onsite_only else None),
        is_remote=True if remote else (False if onsite_only else None),
        posted_at=iso_to_date(item.get("created_at")),
        description=html_to_text(html),
        links=link_keys(html),
        compensation=next((p for p in rest if _MONEY.search(p)), None),
    )


def is_yc(line: str) -> bool:
    return bool(_YC.search(line or ""))


async def fetch(slug: str, company: str | None = None, get: JsonFetch = http_json) -> BoardResult:
    hits = (await get(SEARCH)).get("hits") or []
    story = next((h for h in hits if str(h.get("title", "")).lower().startswith("ask hn: who is hiring")), None)
    if story is None:
        return BoardResult([], complete=False, error="no Who is hiring thread found", can_close=False)
    thread = await get(ITEM.format(id=story.get("objectID") or story.get("story_id")))
    jobs = [job for job in (parse_comment(c) for c in (thread or {}).get("children") or [] if isinstance(c, dict)) if job]
    return BoardResult(jobs, can_close=False)
