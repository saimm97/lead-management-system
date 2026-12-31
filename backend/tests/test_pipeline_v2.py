"""Pipeline v2: new sources, weighted tech stack, cross-source duplicates, clean-up and link checks."""

from datetime import date, datetime, timedelta

import app.models  # noqa: F401
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.api.deps import get_current_user, get_db
from app.api.routes.ai_pipeline import router
from app.core.config import settings
from app.core.database import Base
from app.core.enums import ApprovalStatus, UserRole
from app.models.ai_pipeline import AiPipelineJob, PipelineBoard
from app.models.user import User
from app.pipeline import maintenance
from app.pipeline.ingest import ingest_boards
from app.pipeline.seed_boards import ensure_default_boards
from app.pipeline.skills import PREFERRED, REQUIRED, analyse
from app.pipeline.sources import SOURCES, himalayas, jobicy, recruitee, remoteok, remotive, weworkremotely, workable
from app.pipeline.sources.base import BoardResult, NormalizedJob

TODAY = date.today()


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


async def no_embed(texts):
    return [None] * len(texts)


# ---- source parsers ---------------------------------------------------------------------------


def test_remoteok_skips_legal_notice_and_marks_remote():
    jobs = remoteok.parse([
        {"legal": "terms"},
        {"id": "1", "position": "Senior Python Engineer", "company": "Acme", "url": "https://remoteok.com/remote-jobs/1",
         "location": "US Only", "date": "2026-12-29T16:15:03+00:00", "description": "<p>Python</p>", "salary_min": 0, "salary_max": 0},
    ])
    assert len(jobs) == 1 and jobs[0].is_remote and jobs[0].posted_at == date(2026, 12, 29) and jobs[0].compensation is None


def test_himalayas_restrictions_become_locations():
    jobs = himalayas.parse({"jobs": [
        {"title": "AI Engineer", "companyName": "Acme", "applicationLink": "https://himalayas.app/companies/acme/jobs/ai",
         "guid": "g1", "locationRestrictions": ["United States"], "pubDate": 1798650428, "expiryDate": 1803834427,
         "description": "<p>LLMs</p>", "minSalary": 100000, "maxSalary": 150000, "currency": "USD", "salaryPeriod": "annual"},
        {"title": "Anywhere", "companyName": "B", "guid": "https://himalayas.app/x", "locationRestrictions": [], "pubDate": 1798650428},
    ]})
    assert jobs[0].location == "Remote - United States" and jobs[0].expires_at and "100,000" in jobs[0].compensation
    assert jobs[1].location == "Remote - Worldwide"


def test_jobicy_wwr_remotive_workable_recruitee_parse():
    j = jobicy.parse({"jobs": [{"id": 5, "url": "https://jobicy.com/jobs/5", "jobTitle": "Backend Engineer", "companyName": "Rise8",
                               "jobGeo": "USA", "pubDate": "2026-12-30T15:22:33+00:00", "jobDescription": "<p>Go</p>"}]})
    assert j[0].location == "Remote - USA" and j[0].posted_at == date(2026, 12, 30)
    rss = """<?xml version="1.0"?><rss><channel><item><title>Bounteous: AI Application Engineer</title><region>USA Only</region>
    <description>&lt;p&gt;Python&lt;/p&gt;</description><pubDate>Tue, 01 Dec 2026 18:40:35 +0000</pubDate>
    <guid>https://weworkremotely.com/remote-jobs/x</guid><link>https://weworkremotely.com/remote-jobs/x</link></item></channel></rss>"""
    w = weworkremotely.parse(rss)
    assert (w[0].company, w[0].title, w[0].location) == ("Bounteous", "AI Application Engineer", "Remote - USA Only")
    r = remotive.parse({"jobs": [{"id": 1, "url": "https://remotive.com/remote-jobs/1", "title": "Data Engineer", "company_name": "Y",
                                  "candidate_required_location": "USA", "publication_date": "2026-12-17T08:53:56"}]})
    assert r[0].is_remote and r[0].location == "USA"
    wk = workable.parse("hf", {"name": "Hugging Face", "jobs": [{"title": "ML Engineer", "shortcode": "AB", "url": "https://apply.workable.com/j/AB",
                                                               "telecommuting": True, "published_on": "2026-12-20",
                                                               "locations": [{"country": "United States", "countryCode": "US", "city": "New York"}]}]})
    assert wk[0].company == "Hugging Face" and wk[0].is_remote and wk[0].country_codes == ["US"]
    rc = recruitee.parse("acme", {"offers": [
        {"id": 1, "title": "Backend Engineer", "careers_url": "https://acme.recruitee.com/o/1", "remote": True, "hybrid": False,
         "on_site": False, "location": "United States", "country_code": "US", "published_at": "2026-12-15 10:26:39 UTC",
         "description": "<p>Ruby</p>", "requirements": "<p>Rails</p>", "status": "published"},
        {"id": 2, "title": "Office Engineer", "careers_url": "https://acme.recruitee.com/o/2", "hybrid": True, "status": "published"},
    ]})
    assert rc[0].workplace_type == "remote" and rc[0].posted_at == date(2026, 12, 15) and rc[1].is_remote is False


def test_every_source_has_a_label_and_interval():
    for key, info in SOURCES.items():
        assert info.label and info.min_interval_minutes >= 45 and info.kind in ("ats", "aggregator"), key


# ---- tech stack -------------------------------------------------------------------------------


def test_weighted_stack_follows_sections_and_ignores_boilerplate():
    body = """About Us
We react quickly and love our Go-to-market team. Kubernetes culture!
What you'll do:
Build Python services with Django and PostgreSQL.
Requirements:
5+ years of Python
Strong experience with AWS
Nice to have:
Experience with Kubernetes and React
Benefits
Spring 2026 offsite, Java coffee bar.
"""
    stack = {t.name: t for t in analyse("Senior Backend Engineer (Python)", body)}
    assert set(stack) == {"Python", "Django", "PostgreSQL", "AWS", "Kubernetes", "React"}
    assert stack["Python"].level == REQUIRED and stack["React"].level == PREFERRED
    assert stack["Python"].percent > stack["AWS"].percent > stack["Kubernetes"].percent
    assert round(sum(t.percent for t in stack.values()), 1) == 100.0


def test_ambiguous_words_need_the_technology_spelling():
    names = {t.name for t in analyse("", "We go to market fast, react to feedback, and spring into action.")}
    assert names == set()
    names = {t.name for t in analyse("", "Our stack: Go, React, Spring Boot, Rust and Swift.")}
    assert {"Go", "React", "Spring", "Rust", "Swift"} <= names


# ---- ingest: duplicates, aggregators, freshness -----------------------------------------------


def _job(ats, n, company="Acme", title="Backend Engineer", age=2, location="Remote - United States", **kw):
    return NormalizedJob(ats=ats, external_id=str(n), company=company, title=title, url=f"https://{ats}.test/{n}",
                         location=location, posted_at=TODAY - timedelta(days=age), description="Build Python and Django services for our customers. " * 6, **kw)


async def test_same_job_on_two_sources_is_stored_once_and_aggregators_never_close(db):
    db.add_all([PipelineBoard(ats="greenhouse", slug="acme", company="Acme"), PipelineBoard(ats="remoteok", slug="dev", company="RemoteOK")])
    await db.commit()

    async def gh(slug, company):
        return BoardResult([_job("greenhouse", 1)])

    async def rok(slug, company):
        return BoardResult([_job("remoteok", 9, workplace_type="remote", is_remote=True),
                            _job("remoteok", 10, title="Frontend Engineer", workplace_type="remote", is_remote=True)], can_close=False)

    stats = await ingest_boards(db, adapters={"greenhouse": gh, "remoteok": rok}, embed=no_embed, today=TODAY)
    assert (stats.inserted, stats.duplicates) == (2, 1)
    jobs = (await db.execute(select(AiPipelineJob).order_by(AiPipelineJob.id))).scalars().all()
    assert [j.source for j in jobs] == ["Greenhouse", "RemoteOK"] and jobs[0].description

    async def empty(slug, company):
        return BoardResult([], can_close=False)

    for _ in range(3):
        await ingest_boards(db, adapters={"greenhouse": gh, "remoteok": empty}, embed=no_embed, today=TODAY)
    frontend = (await db.execute(select(AiPipelineJob).where(AiPipelineJob.title == "Frontend Engineer"))).scalar_one()
    assert frontend.closed_at is None


async def test_source_expiry_and_age_cap(db):
    db.add(PipelineBoard(ats="greenhouse", slug="acme", company="Acme"))
    await db.commit()

    async def gh(slug, company):
        return BoardResult([
            _job("greenhouse", 1, expires_at=TODAY + timedelta(days=3)),
            _job("greenhouse", 2, title="Data Engineer", expires_at=TODAY - timedelta(days=1)),
            _job("greenhouse", 3, title="ML Engineer", age=settings.pipeline_max_age_days + 1),
        ])

    stats = await ingest_boards(db, adapters={"greenhouse": gh}, embed=no_embed, today=TODAY)
    assert (stats.inserted, stats.too_old) == (1, 2)
    job = (await db.execute(select(AiPipelineJob))).scalar_one()
    assert job.expires_at == TODAY + timedelta(days=3)


async def test_board_respects_its_minimum_interval(db):
    db.add(PipelineBoard(ats="remotive", slug="software-dev", company="Remotive", last_checked_at=datetime.utcnow() - timedelta(hours=1)))
    await db.commit()
    calls = []

    async def rem(slug, company):
        calls.append(slug)
        return BoardResult([], can_close=False)

    stats = await ingest_boards(db, adapters={"remotive": rem}, embed=no_embed, today=TODAY, force=False)
    assert calls == [] and stats.skipped_boards == 1


async def test_default_boards_are_seeded_once(db, monkeypatch):
    monkeypatch.setattr(settings, "greenhouse_boards", "stripe")
    monkeypatch.setattr(settings, "job_feed_url", "https://remotive.com/api/remote-jobs")
    first = await ensure_default_boards(db)
    await db.commit()
    assert first > 20 and await ensure_default_boards(db) == 0
    feeds = (await db.execute(select(PipelineBoard).where(PipelineBoard.ats == "feed"))).scalars().all()
    assert feeds == []  # a Remotive feed URL is not added twice


# ---- clean-up and link checks -----------------------------------------------------------------


def _stored(**kw):
    data = dict(company="Acme", title="Backend Engineer", source="Greenhouse", url="https://x.test/1", posted_at=TODAY,
                expires_at=TODAY + timedelta(days=20), technologies=[], location="Remote - US", countries=["United States"],
                excerpt="", description="Build Python and Django services for our customers. " * 6, status="new")
    data.update(kw)
    return AiPipelineJob(**data)


async def test_revalidate_closes_old_hybrid_and_non_software_rows(db):
    db.add_all([
        _stored(url="https://x.test/ok"),
        _stored(url="https://x.test/old", posted_at=TODAY - timedelta(days=settings.pipeline_max_age_days + 5)),
        _stored(url="https://x.test/hybrid", location="Hybrid"),
        _stored(url="https://x.test/india", location="Bengaluru, India"),
        _stored(url="https://x.test/mech", title="Mechanical Design Engineer"),
    ])
    await db.commit()
    stats = await maintenance.revalidate_open_jobs(db, today=TODAY)
    open_urls = {j.url for j in (await db.execute(select(AiPipelineJob).where(AiPipelineJob.closed_at.is_(None)))).scalars()}
    assert open_urls == {"https://x.test/ok"} and stats.closed_old == 1 and stats.closed_ineligible == 3


@pytest.mark.parametrize(
    "url, status, final, body, dead",
    [
        ("https://remoteok.com/remote-jobs/abc-123", 404, "", "", True),
        ("https://remoteok.com/remote-jobs/abc-123", 200, "https://remoteok.com/", "", True),
        ("https://himalayas.app/companies/a/jobs/b", 200, "https://himalayas.app/companies/a/jobs/b", "This job is no longer available", True),
        ("https://weworkremotely.com/remote-jobs/x", 200, "https://weworkremotely.com/remote-jobs/x", "<h1>Senior Engineer</h1>", False),
        ("https://jobicy.com/jobs/5", 403, "", "", False),
    ],
)
def test_dead_link_rules(url, status, final, body, dead):
    assert maintenance.is_dead(url, status, final or url, body) is dead


async def test_link_check_closes_dead_aggregator_jobs_only(db):
    db.add_all([
        _stored(url="https://remoteok.com/remote-jobs/gone", ats="remoteok", board_id=None),
        _stored(url="https://remoteok.com/remote-jobs/live", ats="remoteok"),
        _stored(url="https://remoteok.com/remote-jobs/blocked", ats="remoteok"),
    ])
    await db.commit()

    async def probe(url):
        return {"gone": (404, url, ""), "live": (200, url, "<h1>Engineer</h1>"), "blocked": (429, url, "")}[url.rsplit("/", 1)[1]]

    stats = await maintenance.check_links(db, today=TODAY, probe=probe)
    rows = {j.url.rsplit("/", 1)[1]: j for j in (await db.execute(select(AiPipelineJob))).scalars()}
    assert stats.links_checked == 3 and stats.links_dead == 1 and stats.links_unknown == 1
    assert rows["gone"].close_reason == "link dead" and rows["live"].closed_at is None and rows["blocked"].closed_at is None
    assert (await maintenance.check_links(db, today=TODAY, probe=probe)).links_checked == 0  # re-checked tomorrow, not now


# ---- API: sources, boards, scope filter, detail -----------------------------------------------


async def _admin(db):
    user = User(email="a@test.com", password_hash="x", full_name="A", employee_id="a", role=UserRole.ADMIN,
                approval_status=ApprovalStatus.APPROVED)
    db.add(user)
    await db.commit()
    return user


def _client(db, user):
    app = FastAPI()
    app.include_router(router, prefix="/api")

    async def override_db():
        yield db

    async def override_user():
        return user

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def test_sources_boards_and_scope_filter(db):
    admin = await _admin(db)
    db.add_all([
        _stored(url="https://x.test/us", scope="us", ats="greenhouse", technologies=["JavaScript"]),
        _stored(url="https://x.test/ww", scope="worldwide", ats="remoteok", title="Java Developer", technologies=["Java"]),
    ])
    await db.commit()
    async with _client(db, admin) as c:
        added = await c.post("/api/ai-pipeline/boards", json={"ats": "greenhouse", "slug": "https://boards.greenhouse.io/gitlab/jobs/1"})
        bad = await c.post("/api/ai-pipeline/boards", json={"ats": "nope", "slug": "x"})
        toggled = await c.patch(f"/api/ai-pipeline/boards/{added.json()['id']}", json={"active": False})
        sources = await c.get("/api/ai-pipeline/sources")
        us = await c.get("/api/ai-pipeline/jobs", params={"scope": "us"})
        java = await c.get("/api/ai-pipeline/jobs", params={"tech": "Java"})
    assert added.status_code == 201 and added.json()["slug"] == "gitlab" and bad.status_code == 422
    assert toggled.json()["active"] is False
    by_key = {s["key"]: s for s in sources.json()}
    assert by_key["greenhouse"]["boards_total"] == 1 and by_key["remoteok"]["open_jobs"] == 1
    assert [j["url"] for j in us.json()["items"]] == ["https://x.test/us"]
    assert [j["url"] for j in java.json()["items"]] == ["https://x.test/ww"]  # Java does not match JavaScript


async def test_detail_uses_full_description_and_levels(db):
    admin = await _admin(db)
    job = _stored(url="https://x.test/d", description="Requirements:\n" + "Python and FastAPI. " * 20 + "\nNice to have:\nTerraform")
    db.add(job)
    await db.commit()
    async with _client(db, admin) as c:
        body = (await c.get(f"/api/ai-pipeline/jobs/{job.id}")).json()
    levels = {t["name"]: t["level"] for t in body["tech_stack"]}
    assert levels == {"Python": "required", "FastAPI": "required", "Terraform": "preferred"}
    assert body["description"].startswith("Requirements")


async def test_board_adopts_rows_stored_before_boards_and_reports_reasons(db):
    db.add(PipelineBoard(ats="greenhouse", slug="acme", company="Acme"))
    db.add(_stored(url="https://greenhouse.test/1", board_id=None, ats=None))
    await db.commit()

    async def gh(slug, company):
        return BoardResult([_job("greenhouse", 1), _job("greenhouse", 2, location="Remote - India")])

    stats = await ingest_boards(db, adapters={"greenhouse": gh}, embed=no_embed, today=TODAY)
    row = (await db.execute(select(AiPipelineJob))).scalar_one()
    assert (stats.adopted, stats.inserted, stats.duplicates) == (1, 0, 0)
    assert row.board_id is not None and row.ats == "greenhouse" and row.description
    assert stats.reasons == {"non-US region without explicit US eligibility": 1}


def test_html_keeps_headings_bullets_and_paragraphs():
    from app.pipeline.skills import matched_terms
    from app.pipeline.tech import html_to_text

    text = html_to_text(
        "<h3>About Us</h3><p>We are <b>great</b>. We love React culture.</p><p><strong>Requirements</strong></p>"
        "<ul><li>5+ years of Python</li><li>Node.js and AWS</li></ul><p>Thanks</p>"
    )
    assert text == (
        "## About Us\n\nWe are great. We love React culture.\n\n## Requirements\n\n"
        "• 5+ years of Python\n• Node.js and AWS\n\nThanks"
    )
    # React sits in the ignored "About Us" section, so it is not highlighted.
    assert matched_terms("Backend Engineer", text) == ["Node.js", "Python", "AWS"]
