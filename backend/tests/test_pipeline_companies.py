"""Company diversity: company identity, per-company cap, grouped companies, competition and startup
signals, Hacker News "Who is hiring", Y Combinator discovery and board discovery from posting links."""

from datetime import date, timedelta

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
from app.models.ai_pipeline import AiPipelineJob, PipelineBoard, PipelineCompany
from app.models.user import User
from app.pipeline import discovery, maintenance
from app.pipeline.companies import company_key, competition_level
from app.pipeline.ingest import ingest_boards
from app.pipeline.quality import score_job
from app.pipeline.sources import hackernews
from app.pipeline.sources.base import BoardNotFound, BoardResult, NormalizedJob, board_links

TODAY = date.today()
DESC = "## Requirements\n\n• Python and Django\n• AWS\n\n" + "We build useful software for customers. " * 20


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        user = User(email="bd@test.com", password_hash="x", full_name="BD", employee_id="bd", role=UserRole.BD,
                    approval_status=ApprovalStatus.APPROVED)
        session.add(user)
        await session.commit()
        session.info["user"] = user
        yield session
    await engine.dispose()


def _client(db):
    app = FastAPI()
    app.include_router(router, prefix="/api")

    async def override_db():
        yield db

    async def override_user():
        return db.info["user"]

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def _row(company, n, quality=60, family="backend", age=1):
    return AiPipelineJob(company=company, company_key=company_key(company), title=f"Engineer {n}", source="Greenhouse",
                         url=f"https://x.test/{company}/{n}", posted_at=TODAY - timedelta(days=age), expires_at=TODAY + timedelta(days=20),
                         technologies=["Python"], location="Remote - US", countries=["United States"], excerpt="x", description=DESC,
                         status="new", scope="us", quality=quality, role_family=family, role_level="senior")


def test_company_key_merges_spellings():
    assert company_key("Acme, Inc.") == company_key("ACME") == company_key("Acme Inc") == "acme"
    assert company_key("G2i Inc.") == "g2i"
    assert competition_level(25) == "high" and competition_level(10) == "medium" and competition_level(2) == "low"


def test_competition_and_startup_signals_move_the_score():
    common = dict(title="Senior Backend Engineer", company="Acme", ats="greenhouse", scope="us", description=DESC,
                  technologies=["Python", "Django", "AWS"], salary=None, posted_at=TODAY)
    crowded = score_job(**common, open_roles=25)
    small = score_job(**common, open_roles=2, startup="Y Combinator W24")
    assert small.score - crowded.score >= 25
    assert any("high competition" in n for n in crowded.notes) and any("Y Combinator" in n for n in small.notes)


async def test_per_company_cap_keeps_the_best_three_and_reports_the_rest(db):
    db.add_all([_row("GitLab", i, quality=50 + i) for i in range(10)] + [_row("Tiny Startup", 1, quality=55)])
    await db.commit()
    async with _client(db) as c:
        capped = (await c.get("/api/ai-pipeline/jobs", params={"per_company": 3, "page_size": 50})).json()
        everything = (await c.get("/api/ai-pipeline/jobs", params={"page_size": 50})).json()
        one = (await c.get("/api/ai-pipeline/jobs", params={"company": "gitlab", "page_size": 50})).json()
    gitlab = [j for j in capped["items"] if j["company"] == "GitLab"]
    assert len(gitlab) == 3 and {j["quality"] for j in gitlab} == {57, 58, 59}
    assert all(j["company_open_jobs"] == 10 for j in gitlab)
    assert capped["total"] == 4 and capped["companies"] == 2
    assert everything["total"] == 11 and one["total"] == 10


async def test_group_by_company_lists_one_row_per_company(db):
    db.add_all([_row("GitLab", i, family="devops" if i % 2 else "backend") for i in range(6)] + [_row("Tiny Startup", 1, quality=80)])
    db.add(PipelineCompany(key="tinystartup", name="Tiny Startup", is_startup=True, yc_batch="W24", team_size=8, discovered_via="yc"))
    await db.commit()
    async with _client(db) as c:
        page = (await c.get("/api/ai-pipeline/companies")).json()
        fewest = (await c.get("/api/ai-pipeline/companies", params={"sort": "fewest"})).json()
        named = (await c.get("/api/ai-pipeline/companies", params={"name": "git"})).json()
    by_key = {item["key"]: item for item in page["items"]}
    assert page["total"] == 2
    assert by_key["gitlab"]["jobs"] == 6 and by_key["gitlab"]["families"] == {"backend": 3, "devops": 3}
    assert by_key["tinystartup"]["is_startup"] and "Y Combinator" in by_key["tinystartup"]["startup_reason"]
    assert by_key["tinystartup"]["competition"] == "low"
    assert fewest["items"][0]["key"] == "tinystartup"
    assert [i["key"] for i in named["items"]] == ["gitlab"]


def test_hacker_news_comments_become_jobs():
    job = hackernews.parse_comment({
        "id": 7, "author": "a", "created_at": "2026-12-01T16:02:00.000Z",
        "text": "Acme (YC W24) | Senior Backend Engineer | REMOTE (US only) | $150k-$190k<p>Python. Apply: "
                "<a href=\"https://jobs.ashbyhq.com/acme\">jobs</a></p>",
    })
    assert (job.company, job.title, job.is_remote) == ("Acme", "Senior Backend Engineer", True)
    assert job.url == "https://news.ycombinator.com/item?id=7" and job.links == ["ashby:acme"] and "$150k" in job.compensation
    onsite = hackernews.parse_comment({"id": 8, "author": "b", "created_at": "2026-12-01T00:00:00Z",
                                       "text": "Shepherd | ONSITE | San Francisco<p>x</p>"})
    assert onsite.is_remote is False


async def test_hacker_news_fetch_reads_the_latest_who_is_hiring_thread():
    async def get(url):
        if "search_by_date" in url:
            return {"hits": [{"title": "Ask HN: Who wants to be hired?", "objectID": "1"},
                             {"title": "Ask HN: Who is hiring? (December 2026)", "objectID": "2"}]}
        assert url.endswith("/items/2")
        return {"children": [{"id": 3, "author": "x", "created_at": "2026-12-01T00:00:00Z", "text": "Co | Engineer | REMOTE (US)<p>y</p>"}]}

    result = await hackernews.fetch("latest", get=get)
    assert [j.company for j in result.jobs] == ["Co"] and result.can_close is False


def test_board_links_are_found_in_posting_html():
    html = ('Apply <a href="https://boards.greenhouse.io/acme/jobs/1">here</a> or https://jobs.lever.co/beta/abc '
            'https://jobs.ashbyhq.com/Gamma https://apply.workable.com/delta/j/X https://epsilon.recruitee.com/o/x')
    assert board_links(html) == [("greenhouse", "acme"), ("lever", "beta"), ("ashby", "Gamma"), ("workable", "delta"), ("recruitee", "epsilon")]


async def test_aggregator_posts_link_new_company_boards(db):
    db.add(PipelineBoard(ats="weworkremotely", slug="programming", company="WWR"))
    db.add(PipelineBoard(ats="greenhouse", slug="known", company="Known"))
    await db.commit()

    async def site(slug, company):
        return BoardResult([
            NormalizedJob(ats="weworkremotely", external_id="1", company="Newco", title="Senior Backend Engineer",
                          url="https://wwr.test/1", location="Remote - USA Only", workplace_type="remote", is_remote=True,
                          posted_at=TODAY, description=DESC, links=["ashby:newco", "greenhouse:known"]),
        ], can_close=False)

    stats = await ingest_boards(db, adapters={"weworkremotely": site, "greenhouse": lambda *_: None}, embed=_no_embed, today=TODAY, ats="weworkremotely")
    boards = {(b.ats, b.slug) for b in (await db.execute(select(PipelineBoard))).scalars()}
    assert stats.boards_discovered == 1 and ("ashby", "newco") in boards


async def _no_embed(texts):
    return [None] * len(texts)


async def test_yc_directory_sync_and_board_probing(db, monkeypatch):
    monkeypatch.setattr(settings, "pipeline_discovery_batch", 10)
    directory = [
        {"name": "Rescale", "slug": "rescale", "website": "https://rescale.com", "batch": "Winter 2012", "isHiring": True,
         "status": "Active", "regions": ["United States of America", "Remote"], "team_size": 250},
        {"name": "CircuitHub", "slug": "circuithub", "batch": "Winter 2012", "isHiring": True, "status": "Active",
         "regions": ["United Kingdom", "Europe"], "team_size": 58},
        {"name": "Tiny AI", "slug": "tiny-ai", "website": "https://tinyai.dev", "batch": "Summer 2026", "isHiring": True,
         "status": "Active", "regions": ["Remote"], "team_size": 4},
    ]

    async def get(url):
        return directory

    async def ashby(slug, company):
        if slug == "tinyai":
            return BoardResult([])
        raise BoardNotFound(slug)

    async def other(slug, company):
        raise BoardNotFound(slug)

    stats = await discovery.run_discovery(db, get=get, adapters={"ashby": ashby, "greenhouse": other, "lever": other, "workable": other})
    companies = {c.key: c for c in (await db.execute(select(PipelineCompany))).scalars()}
    assert stats.yc_companies == 2 and "circuithub" not in companies  # UK/Europe only
    assert stats.probed == 2 and stats.boards_found == 1
    assert companies["tinyai"].board_found == "ashby/tinyai" and companies["rescale"].board_found == "none"
    assert (await discovery.sync_yc(db, get=get)) == 0  # read at most once a day
    again = await discovery.probe_startups(db, 10, {"ashby": ashby})
    assert again == (0, 0)  # nobody is probed twice within 30 days


async def test_maintenance_scores_competition_and_startups(db):
    db.add_all([_row("GitLab", i) for i in range(22)] + [_row("Tiny AI", 1)])
    db.add(PipelineCompany(key="tinyai", name="Tiny AI", is_startup=True, yc_batch="Summer 2026", team_size=4, discovered_via="yc"))
    await db.commit()
    await maintenance.revalidate_open_jobs(db, today=TODAY)
    rows = (await db.execute(select(AiPipelineJob))).scalars().all()
    gitlab = next(r for r in rows if r.company == "GitLab")
    tiny = next(r for r in rows if r.company == "Tiny AI")
    assert tiny.quality > gitlab.quality
    assert any("high competition" in n for n in gitlab.quality_notes)
    assert any("Y Combinator" in n for n in tiny.quality_notes)
