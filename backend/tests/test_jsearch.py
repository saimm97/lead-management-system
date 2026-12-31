"""JSearch button: parsing, direct-link preference, cooldown, monthly cap, never on the hourly schedule."""

from datetime import date, datetime, timedelta

import app.models  # noqa: F401
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.models.ai_pipeline import AiPipelineJob, PipelineBoard, SourceUsage
from app.pipeline import jsearch_quota
from app.pipeline.ingest import ingest_boards
from app.pipeline.sources import jsearch

TODAY = date.today()
DESC = "## Requirements\n\n• Python, Django and AWS\n\n" + "You will build backend services for our customers. " * 20


def sample(n=2):
    return {
        "status": "OK",
        "data": [
            {
                "job_id": "a1", "job_title": "Senior Backend Engineer", "employer_name": "Acme", "employer_website": "https://acme.com",
                "job_publisher": "BeBee", "job_apply_link": "https://bebee.com/job/1", "job_is_remote": True,
                "job_posted_at_datetime_utc": f"{TODAY.isoformat()}T10:00:00.000Z", "job_location": "United States", "job_country": "US",
                "job_description": DESC, "job_salary_string": "$150K-$190K a year",
                "apply_options": [
                    {"publisher": "BeBee", "apply_link": "https://bebee.com/job/1", "is_direct": False},
                    {"publisher": "LinkedIn", "apply_link": "https://www.linkedin.com/jobs/view/1", "is_direct": False},
                    {"publisher": "Acme Careers", "apply_link": "https://boards.greenhouse.io/acme/jobs/9", "is_direct": True},
                ],
            },
            {
                "job_id": "b2", "job_title": "Full Stack Developer", "employer_name": "Beta", "job_publisher": "LinkedIn",
                "job_apply_link": "https://www.linkedin.com/jobs/view/2", "job_is_remote": True,
                "job_posted_at_timestamp": int(datetime.combine(TODAY, datetime.min.time()).timestamp()),
                "job_city": "Austin", "job_state": "TX", "job_country": "US", "job_description": DESC,
                "apply_options": [{"publisher": "LinkedIn", "apply_link": "https://www.linkedin.com/jobs/view/2"}],
            },
        ][:n],
    }


def test_google_anywhere_under_us_search_is_a_us_job_not_worldwide():
    item = sample(1)
    item["data"][0]["job_location"] = "Anywhere"
    (job,) = jsearch.parse(item)
    assert job.location == "Remote - United States"


def test_parse_prefers_the_employer_link_and_records_the_site():
    acme, beta = jsearch.parse(sample())
    assert acme.url == "https://boards.greenhouse.io/acme/jobs/9" and acme.publisher == "Acme Careers"
    assert "greenhouse:acme" in acme.links  # the employer's board is discovered too
    assert beta.url.startswith("https://www.linkedin.com") and beta.publisher == "LinkedIn"
    assert beta.location == "Remote - Austin, TX, US" and beta.posted_at == TODAY and beta.is_remote


@pytest.fixture
async def db(monkeypatch):
    monkeypatch.setattr(settings, "jsearch_api_key", "test-key")
    monkeypatch.setattr(settings, "jsearch_monthly_limit", 3)
    monkeypatch.setattr(settings, "jsearch_cooldown_hours", 4)
    monkeypatch.setattr(settings, "pipeline_link_check_batch", 0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def test_one_request_per_click_then_locked_and_capped(db):
    calls = []

    async def get(url):
        calls.append(url)
        return sample()

    summary = await jsearch_quota.run_fetch(db, get=get)
    assert len(calls) == 1 and "work_from_home=true" in calls[0] and "country=us" in calls[0]
    assert summary["new"] == 2 and summary["publishers"] == {"Acme Careers": 1, "LinkedIn": 1}
    jobs = {j.company: j for j in (await db.execute(select(AiPipelineJob))).scalars()}
    assert jobs["Beta"].publisher == "LinkedIn" and jobs["Acme"].source.startswith("JSearch")

    with pytest.raises(jsearch_quota.QuotaBlocked) as locked:
        await jsearch_quota.run_fetch(db, get=get)
    assert locked.value.retry_after > 3 * 3600 and len(calls) == 1
    state = await jsearch_quota.status(db)
    assert state["used"] == 1 and state["left"] == 2 and state["available"] is False

    usage = (await db.execute(select(SourceUsage))).scalar_one()
    usage.last_used_at = datetime.utcnow() - timedelta(hours=5)
    usage.requests = 3
    await db.commit()
    with pytest.raises(jsearch_quota.QuotaBlocked) as capped:
        await jsearch_quota.run_fetch(db, get=get)
    assert "used up" in capped.value.reason and len(calls) == 1


async def test_failed_call_still_counts_and_rotates_the_query(db):
    async def boom(url):
        raise RuntimeError("upstream down")

    summary = await jsearch_quota.run_fetch(db, get=boom)
    state = await jsearch_quota.status(db)
    assert "upstream down" in summary["error"] and state["used"] == 1
    assert state["next_query"] == jsearch.QUERIES[1]


async def test_hourly_schedule_never_spends_jsearch_requests(db):
    db.add(PipelineBoard(ats="jsearch", slug="button", company="JSearch"))
    await db.commit()
    called = []

    async def adapter(slug, company):
        called.append(slug)
        raise AssertionError("must not be called")

    async def no_embed(texts):
        return [None] * len(texts)

    await ingest_boards(db, adapters={"jsearch": adapter}, embed=no_embed, today=TODAY)
    assert called == []
