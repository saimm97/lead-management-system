"""Startup discovery: find more distinct (and less contested) companies to fetch jobs from.

  * Y Combinator: once a day the community-maintained list of hiring YC companies is read
    (https://yc-oss.github.io/api/companies/hiring.json). Companies that hire in the US or remotely are
    stored as startups.
  * Board probing: each run takes a small batch of those startups and looks for their public job board on
    Ashby, Greenhouse, Lever and Workable (most YC startups use one of them). A board that answers is added
    as a source; a company without one is marked so it is not probed again for 30 days.

Probing is batched (PIPELINE_DISCOVERY_BATCH per run) so each run makes a bounded number of requests.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_pipeline import PipelineBoard, PipelineCompany
from app.pipeline.companies import upsert_company
from app.pipeline.probe import slug_candidates
from app.pipeline.sources import ADAPTERS
from app.pipeline.sources.base import BoardNotFound, http_json

logger = logging.getLogger(__name__)

YC_URL = "https://yc-oss.github.io/api/companies/hiring.json"
YC_MARKER = ("ycdirectory", "hiring")  # a board row used only to remember when the YC list was last read
PROBE_ORDER = ("ashby", "greenhouse", "lever", "workable")
US_REGIONS = re.compile(r"united states|america|remote|north america|usa", re.I)
REPROBE_DAYS = 30


@dataclass
class DiscoveryStats:
    yc_companies: int = 0
    probed: int = 0
    boards_found: int = 0


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _domain_stem(website: str | None) -> str | None:
    host = (urlsplit(website or "").hostname or "").removeprefix("www.")
    stem = host.split(".")[0] if host else ""
    return stem or None


def yc_candidates(raw: list) -> list[dict]:
    """Hiring YC companies that are active and hire in the US or remotely."""
    out: list[dict] = []
    for item in raw or []:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        if item.get("isHiring") is False or str(item.get("status") or "Active").lower() not in ("active", "public"):
            continue
        regions = [str(r) for r in (item.get("regions") or [])]
        if regions and not any(US_REGIONS.search(r) for r in regions):
            continue
        out.append(item)
    return out


async def sync_yc(db: AsyncSession, get=http_json, force: bool = False) -> int:
    marker = await db.scalar(select(PipelineBoard).where(PipelineBoard.ats == YC_MARKER[0], PipelineBoard.slug == YC_MARKER[1]))
    if marker is None:
        marker = PipelineBoard(ats=YC_MARKER[0], slug=YC_MARKER[1], company="Y Combinator directory", active=False)
        db.add(marker)
    if not force and marker.last_checked_at and _now() - marker.last_checked_at < timedelta(hours=settings.pipeline_yc_sync_hours):
        return 0
    marker.last_checked_at = _now()
    try:
        raw = await get(YC_URL)
    except Exception as exc:  # network: try again next run
        marker.last_error = f"{type(exc).__name__}: {exc}"[:300]
        await db.commit()
        return 0
    marker.last_error = None
    count = 0
    for item in yc_candidates(raw if isinstance(raw, list) else []):
        team = item.get("team_size")
        await upsert_company(
            db, str(item["name"]), "yc", website=item.get("website"), team_size=team if isinstance(team, int) else None,
            yc_batch=item.get("batch"), yc_slug=item.get("slug"), regions=item.get("regions"), is_startup=True,
        )
        count += 1
    marker.job_count = count
    await db.commit()
    return count


async def _probe(company: PipelineCompany, adapters: dict) -> str | None:
    slugs: list[str] = []
    for slug in [company.yc_slug, _domain_stem(company.website), *slug_candidates(company.name)]:
        if slug and slug not in slugs:
            slugs.append(slug)
    for ats in PROBE_ORDER:
        adapter = adapters.get(ats)
        if adapter is None:
            continue
        for slug in slugs[:3]:
            try:
                result = await adapter(slug, company.name)
            except BoardNotFound:
                continue
            except Exception:  # network or bad payload: not this one
                continue
            if result.complete and not result.error:
                return f"{ats}/{slug}"
    return None


async def probe_startups(db: AsyncSession, batch: int, adapters: dict | None = None) -> tuple[int, int]:
    """Look for the job boards of a batch of not-yet-probed startups. Returns (probed, found)."""
    adapters = adapters or ADAPTERS
    stale = _now() - timedelta(days=REPROBE_DAYS)
    companies = (
        await db.execute(
            select(PipelineCompany)
            .where(PipelineCompany.is_startup.is_(True), PipelineCompany.yc_batch.is_not(None),
                   or_(PipelineCompany.probed_at.is_(None), (PipelineCompany.board_found == "none") & (PipelineCompany.probed_at < stale)))
            .order_by(PipelineCompany.probed_at.is_not(None), PipelineCompany.team_size.asc().nulls_last(), PipelineCompany.id)
            .limit(max(0, batch))
        )
    ).scalars().all()
    if not companies:
        return 0, 0
    gate = asyncio.Semaphore(6)

    async def one(company):
        async with gate:
            return company, await _probe(company, adapters)

    results = await asyncio.gather(*(one(c) for c in companies))
    existing = {(a, s.lower()) for a, s in (await db.execute(select(PipelineBoard.ats, PipelineBoard.slug))).all()}
    found = 0
    for company, hit in results:
        company.probed_at = _now()
        company.board_found = hit or "none"
        if hit:
            ats, slug = hit.split("/", 1)
            if (ats, slug.lower()) not in existing:
                db.add(PipelineBoard(ats=ats, slug=slug, company=company.name, active=True))
                existing.add((ats, slug.lower()))
                found += 1
    await db.commit()
    return len(companies), found


async def run_discovery(db: AsyncSession, get=http_json, adapters: dict | None = None) -> DiscoveryStats:
    stats = DiscoveryStats()
    stats.yc_companies = await sync_yc(db, get=get)
    if settings.pipeline_discovery_batch > 0:
        stats.probed, stats.boards_found = await probe_startups(db, settings.pipeline_discovery_batch, adapters)
    return stats
