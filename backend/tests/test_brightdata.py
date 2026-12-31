"""Bright Data: parsing LinkedIn records, spreading the monthly budget, never overspending, keeping paid snapshots."""

from datetime import date, datetime

import app.models  # noqa: F401
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.models.ai_pipeline import AiPipelineJob, SourceUsage
from app.pipeline import brightdata_quota
from app.pipeline.sources import brightdata

TODAY = date.today()
DESC = "## Requirements\n\n• Python, FastAPI and AWS\n\n" + "You will build backend services used by our customers every day. " * 15


def linkedin(n, company="Acme", applicants=12):
    return [
        {
            "url": f"https://www.linkedin.com/jobs/view/{i}", "job_posting_id": str(i), "job_title": f"Senior Python Engineer {i}",
            "company_name": f"{company}{i}", "job_location": "United States", "job_description_formatted": DESC + " This role is fully remote.",
            "job_posted_date": f"{TODAY.isoformat()}T08:00:00.000Z", "job_num_applicants": applicants, "country_code": "US",
            "apply_link": f"https://jobs.lever.co/{company.lower()}{i}/abc", "job_base_pay_range": "$150,000.00/yr - $190,000.00/yr",
            "application_availability": True,
        }
        for i in range(n)
    ]


def test_parse_linkedin_record():
    (job,), bad = brightdata.parse(brightdata.DATASETS["linkedin"], linkedin(1), TODAY)
    assert bad == 0 and job.publisher == "LinkedIn" and job.applicants == 12 and job.posted_at == TODAY
    assert job.location == "Remote - United States" and job.url.startswith("https://jobs.lever.co")
    assert "lever:acme0" in job.links and job.compensation.startswith("$150,000")


def test_linkedin_city_without_remote_in_the_posting_is_not_remote():
    row = linkedin(1)[0] | {"job_location": "Plymouth, MN", "job_description_formatted": "Build delivery systems. " * 30}
    (job,), _ = brightdata.parse(brightdata.DATASETS["linkedin"], [row], TODAY)
    assert job.is_remote is None and job.location == "Plymouth, MN"
    row["job_description_formatted"] = "This is a fully remote role open to candidates across the US. " * 10
    (job,), _ = brightdata.parse(brightdata.DATASETS["linkedin"], [row], TODAY)
    assert job.is_remote is True and job.location == "Remote - Plymouth, MN"


def test_parse_skips_errors_and_closed_jobs():
    rows = linkedin(2) + [{"error": "dead page", "error_code": "dead_page"}]
    rows[1]["application_availability"] = False
    jobs, bad = brightdata.parse(brightdata.DATASETS["linkedin"], rows, TODAY)
    assert len(jobs) == 1 and bad == 1


def test_budget_is_spread_over_the_month(monkeypatch):
    monkeypatch.setattr(settings, "brightdata_monthly_limit", 4500)
    monkeypatch.setattr(settings, "brightdata_run_hours", 8)
    first = brightdata_quota.run_budget(0, datetime(2027, 1, 1, 0))
    assert 40 <= first <= 55  # ~4500 / 93 runs
    assert brightdata_quota.run_budget(4490, datetime(2027, 1, 30, 0)) == 10
    assert brightdata_quota.run_budget(4500, datetime(2027, 1, 30, 0)) == 0
    assert brightdata_quota.run_budget(1000, datetime(2027, 1, 31, 20)) == 500  # last run uses what is left, at most 500 at once


@pytest.fixture
async def db(monkeypatch):
    monkeypatch.setattr(settings, "brightdata_api_key", "test")
    monkeypatch.setattr(settings, "brightdata_monthly_limit", 100)
    monkeypatch.setattr(settings, "pipeline_link_check_batch", 0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def no_embed(texts):
    return [None] * len(texts)


async def test_run_caps_request_counts_records_and_ingests(db, monkeypatch):
    calls = []

    async def trigger(dataset, keywords, per_query, total):
        calls.append((dataset.key, len(keywords), per_query, total))
        return f"sd_{dataset.key}"

    async def progress(snapshot):
        return {"status": "ready"}

    async def download(snapshot):
        return linkedin(5) if snapshot == "sd_linkedin" else []

    monkeypatch.setattr(brightdata, "trigger", trigger)
    monkeypatch.setattr(brightdata, "progress", progress)
    monkeypatch.setattr(brightdata, "download", download)
    summary = await brightdata_quota.run(db, embed=no_embed)
    assert calls and all(total <= summary["budget"] for _, _, _, total in calls)
    assert sum(total for *_, total in calls) <= summary["budget"] <= 100
    assert summary["new"] == 5 and summary["datasets"]["LinkedIn"]["records"] == 5
    usage = (await db.execute(select(SourceUsage))).scalar_one()
    assert usage.requests == 5
    job = (await db.execute(select(AiPipelineJob).limit(1))).scalar_one()
    assert job.applicants == 12 and any("applicants" in n for n in job.quality_notes)

    with pytest.raises(brightdata_quota.QuotaBlocked):
        await brightdata_quota.run(db, embed=no_embed)  # 8-hour gap between runs


async def test_unfinished_snapshot_is_collected_next_time_without_paying_again(db, monkeypatch):
    ready = {"value": False}
    triggers = []

    async def trigger(dataset, keywords, per_query, total):
        triggers.append(dataset.key)
        return f"sd_{dataset.key}"

    async def progress(snapshot):
        return {"status": "ready" if ready["value"] else "running"}

    async def download(snapshot):
        return linkedin(3) if snapshot == "sd_linkedin" else []

    monkeypatch.setattr(brightdata, "trigger", trigger)
    monkeypatch.setattr(brightdata, "progress", progress)
    monkeypatch.setattr(brightdata, "download", download)
    monkeypatch.setattr(settings, "brightdata_wait_minutes", 0)
    first = await brightdata_quota.run(db, embed=no_embed)
    assert first["waiting"] and first.get("new", 0) == 0
    n = len(triggers)
    ready["value"] = True
    monkeypatch.setattr(settings, "brightdata_wait_minutes", 1)
    second = await brightdata_quota.run(db, embed=no_embed)  # pending snapshots skip the 8-hour gap
    assert len(triggers) == n and second["new"] == 3


async def test_nothing_runs_when_the_month_is_used_up(db, monkeypatch):
    db.add(SourceUsage(source="brightdata", month=datetime.utcnow().strftime("%Y-%m"), requests=100, next_query=0))
    await db.commit()
    with pytest.raises(brightdata_quota.QuotaBlocked) as blocked:
        await brightdata_quota.run(db, embed=no_embed)
    assert "used up" in blocked.value.reason


async def test_failed_trigger_does_not_start_the_8_hour_wait(db, monkeypatch):
    async def trigger(dataset, keywords, per_query, total):
        raise brightdata.BrightDataError("trigger linkedin: HTTP 400 Customer is not active")

    monkeypatch.setattr(brightdata, "trigger", trigger)
    summary = await brightdata_quota.run(db, embed=no_embed)
    assert "not active" in summary["errors"][0]
    state = await brightdata_quota.status(db)
    assert state["available"] is True and state["used"] == 0
