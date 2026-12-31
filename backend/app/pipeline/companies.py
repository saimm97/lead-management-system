"""Company identity and company-level signals.

  * company_key       one key per company however a source spells it ("Acme, Inc." == "ACME" == "Acme Inc")
  * competition       a company with many open roles at once is usually large and gets thousands of applicants
  * startup signals   Y Combinator, Hacker News "Who is hiring", small team size, an Ashby job board
"""

from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_pipeline import PipelineCompany

_SUFFIX = re.compile(
    r"\b(inc|incorporated|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|gmbh|plc|sa|s\.a|bv|ag|pty|pvt|"
    r"technologies|technology|labs|hq|group|holdings)\b\.?",
    re.I,
)
SMALL_TEAM = 100  # people; YC data gives team size


def company_key(name: str) -> str:
    text = _SUFFIX.sub(" ", (name or "").lower().replace("&", " and "))
    key = re.sub(r"[^a-z0-9]+", "", text)
    return key or re.sub(r"[^a-z0-9]+", "", (name or "").lower()) or "unknown"


def competition_level(open_roles: int) -> str:
    if open_roles >= 20:
        return "high"
    if open_roles >= 8:
        return "medium"
    return "low"


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def upsert_company(db: AsyncSession, name: str, via: str, **fields) -> PipelineCompany:
    """Create the company row if it is new; fill empty fields from a richer source."""
    key = company_key(name)
    row = await db.scalar(select(PipelineCompany).where(PipelineCompany.key == key))
    if row is None:
        row = PipelineCompany(key=key, name=(name or key)[:255], discovered_via=via, first_seen_at=_now(), is_startup=False)
        db.add(row)
    for field, value in fields.items():
        if value in (None, "", []):
            continue
        if field == "is_startup":
            row.is_startup = row.is_startup or bool(value)
        elif getattr(row, field, None) in (None, "", []):
            setattr(row, field, value)
    return row


async def company_index(db: AsyncSession) -> dict[str, PipelineCompany]:
    rows = (await db.execute(select(PipelineCompany))).scalars().all()
    return {row.key: row for row in rows}
