"""Go-live acceptance tests for the AI pipeline (docs/AI_PIPELINE_TEST_PLAN.md lists the same cases).

Persona: an SDR hunting leads for an engineer who lives in the United States. Realistic postings from
several sources go through the real ingest, then the real API is queried the way the screen does.
Every case here must pass before go-live.
"""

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
from app.models.ai_pipeline import AiPipelineJob, PipelineBoard
from app.models.lead import Lead
from app.models.profile import Profile
from app.models.user import User
from app.pipeline import maintenance
from app.pipeline.ingest import ingest_boards
from app.pipeline.skills import analyse
from app.pipeline.sources.base import BoardResult, NormalizedJob
from app.services.ai_pipeline import suggest_engineers

TODAY = date.today()
LONG = (
    "## About the role\n\nYou will build and run services used by millions of people.\n\n"
    "## Requirements\n\n• 5+ years of Python\n• Strong experience with Django and PostgreSQL\n• AWS and Docker in production\n\n"
    "## Nice to have\n\n• Kubernetes\n\n## Benefits\n\nHealth insurance, 401k, home office budget. " + "We value ownership. " * 60
)


def job(ats, n, title="Senior Backend Engineer", company="Acme", location="Remote - United States", age=2,
        description=LONG, **kw):
    return NormalizedJob(ats=ats, external_id=str(n), company=company, title=title, url=f"https://{ats}.test/{n}",
                         location=location, posted_at=TODAY - timedelta(days=age), description=description, **kw)


def aggr(n, **kw):
    kw.setdefault("workplace_type", "remote")
    kw.setdefault("is_remote", True)
    return job("weworkremotely", n, **kw)


# What the sources return on one run: a mix of good leads and everything that must be filtered out.
COMPANY_BOARD = [
    job("greenhouse", 1, compensation="USD 180,000-220,000 per year"),                            # good US lead
    job("greenhouse", 2, title="Senior Frontend Engineer", location="Remote - US or Canada"),     # US + Canada
    job("greenhouse", 3, title="Backend Engineer", location="Remote - India"),                    # India: never
    job("greenhouse", 4, title="Platform Engineer", location="Bengaluru, India"),                 # on-site India
    job("greenhouse", 5, title="Software Engineer", location="Toronto, Canada", workplace_type="remote"),  # Canada only
    job("greenhouse", 6, title="Data Engineer", location="Remote - United States",
        description="This is a hybrid role: 3 days a week in the office in Austin. " + LONG),     # hybrid
    job("greenhouse", 7, title="Software Engineer Intern"),                                       # intern
    job("greenhouse", 8, title="Vice President of Engineering"),                                  # executive
    job("greenhouse", 9, title="Product Manager, Data Platform"),                                 # not engineering
    job("greenhouse", 10, title="Staff Machine Learning Engineer", age=settings.pipeline_max_age_days + 3),  # too old
    job("greenhouse", 11, title="Senior Full Stack Engineer (React, Node.js)", company="Globex"),  # also on WWR
]
JOB_SITE = [
    aggr(101, title="Senior Python Developer", company="Initech", location="Remote - Anywhere in the World"),
    aggr(102, title="Senior DevOps Engineer", company="Proxify AB", location="Remote - Anywhere in the World",
         description="Located in the CET timezone (+/- 3 hours), we are unable to consider applications from candidates in other time zones. " + LONG),
    aggr(103, title="Founding Engineer", company="Clera", location="Remote - Anywhere in the World",
         description="Based in Latin America or Eastern Europe and able to work remotely. " + LONG),
    aggr(104, title="Backend Engineer", company="Hooli", location="Remote",
         description="Candidates must be authorized to work in the US. " + LONG),
    aggr(105, title="Go Engineer", company="Pied Piper", location="Distributed"),
    aggr(106, title="Senior Software Engineer", company="Umbrella", location="Remote - Latin America Only"),
    aggr(107, title="Engineering PhD", company="micro1", location="Remote - Anywhere in the World",
         description="Pay: $80–95/hour. Short-term pilot evaluating AI model responses. " + LONG),
    aggr(108, title="Senior Full Stack Engineer (React, Node.js)", company="Globex", location="Remote - USA Only"),
    aggr(109, title="Java Developer", company="G2i Inc.", location="Remote - USA Only",
         description="G2i connects developers with client companies. We are looking for a Java developer for a client project. "
                     "Apply through our talent network and our team will match you with the right engagement. "
                     "Experience with Java and Spring is required for this client."),
    aggr(110, title="Senior Backend Engineer", company="Vandelay", location="Remote - Europe Only"),
]


@pytest.fixture
async def db(monkeypatch):
    monkeypatch.setattr(settings, "pipeline_link_check_batch", 0)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add_all([PipelineBoard(ats="greenhouse", slug="acme", company="Acme"),
                         PipelineBoard(ats="weworkremotely", slug="programming", company="WWR")])
        await session.commit()

        async def board(slug, company):
            return BoardResult(list(COMPANY_BOARD))

        async def site(slug, company):
            return BoardResult(list(JOB_SITE), can_close=False)

        await ingest_boards(session, adapters={"greenhouse": board, "weworkremotely": site}, embed=_no_embed, today=TODAY)
        await maintenance.revalidate_open_jobs(session, today=TODAY)
        user = User(email="sdr@test.com", password_hash="x", full_name="SDR", employee_id="sdr", role=UserRole.BD,
                    approval_status=ApprovalStatus.APPROVED)
        session.add(user)
        await session.commit()
        session.info["user"] = user
        yield session
    await engine.dispose()


async def _no_embed(texts):
    return [None] * len(texts)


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


async def _list(db, **params):
    params.setdefault("page_size", 50)
    async with _client(db) as c:
        body = (await c.get("/api/ai-pipeline/jobs", params=params)).json()
    return {(j["company"], j["title"]): j for j in body["items"]}


async def test_tc01_us_persona_sees_only_jobs_open_to_us_residents(db):
    jobs = await _list(db)
    companies = {c for c, _ in jobs}
    assert ("Acme", "Senior Backend Engineer") in jobs
    assert all(j["scope"] in {"us", "us_canada", "americas", "worldwide", "remote_unspecified", "europe_us"} for j in jobs.values())
    assert not any("India" in j["location"] or "Canada" == j["location"].split(",")[-1].strip() for j in jobs.values())
    assert {"Umbrella", "Vandelay", "Clera", "Proxify AB", "micro1"}.isdisjoint(companies)


async def test_tc02_us_only_filter_returns_only_us_only_jobs(db):
    jobs = await _list(db, scope="us", min_quality=0)
    assert jobs and all(j["scope"] == "us" for j in jobs.values())
    assert ("Hooli", "Backend Engineer") in jobs  # "must be authorized to work in the US" makes a bare "Remote" US-only


async def test_tc03_worldwide_means_explicitly_worldwide(db):
    worldwide = await _list(db, scope="worldwide", min_quality=0)
    assert set(worldwide) == {("Initech", "Senior Python Developer")}
    unstated = await _list(db, scope="remote_unspecified", min_quality=0)
    assert ("Pied Piper", "Go Engineer") in unstated


async def test_tc04_tc05_description_limits_override_a_worldwide_label(db):
    rows = {j.company: j for j in (await db.execute(select(AiPipelineJob))).scalars()}
    assert "Proxify AB" not in rows  # CET time zone only
    assert "Clera" not in rows  # Latin America or Eastern Europe only


async def test_tc07_region_only_jobs_are_rejected_and_us_canada_is_kept(db):
    stored = {(j.company, j.title) for j in (await db.execute(select(AiPipelineJob))).scalars()}
    for title in ("Backend Engineer", "Platform Engineer", "Software Engineer"):
        assert ("Acme", title) not in stored
    assert ("Umbrella", "Senior Software Engineer") not in stored
    jobs = await _list(db, scope="us,us_canada,americas", min_quality=0)
    assert ("Acme", "Senior Frontend Engineer") in jobs


async def test_tc08_tc09_tc10_hybrid_old_and_not_a_lead_postings_never_appear(db):
    stored = {j.title for j in (await db.execute(select(AiPipelineJob))).scalars()}
    for title in ("Data Engineer", "Software Engineer Intern", "Vice President of Engineering",
                  "Product Manager, Data Platform", "Staff Machine Learning Engineer", "Engineering PhD"):
        assert title not in stored


async def test_tc11_the_same_job_on_two_sources_is_listed_once_from_the_employer(db):
    rows = [j for j in (await db.execute(select(AiPipelineJob))).scalars()
            if j.company == "Globex" and j.closed_at is None]
    assert len(rows) == 1 and rows[0].ats == "greenhouse"


async def test_tc12_closing_rules(db):
    board = (await db.execute(select(PipelineBoard).where(PipelineBoard.ats == "greenhouse"))).scalar_one()

    async def without_first(slug, company):
        return BoardResult([j for j in COMPANY_BOARD if j.external_id != "1"])

    async def empty_site(slug, company):
        return BoardResult([], can_close=False)

    for _ in range(2):
        board.last_checked_at = None
        await ingest_boards(db, adapters={"greenhouse": without_first, "weworkremotely": empty_site}, embed=_no_embed, today=TODAY)
    rows = {j.url: j for j in (await db.execute(select(AiPipelineJob))).scalars()}
    assert rows["https://greenhouse.test/1"].closed_at == TODAY  # gone from the employer's board
    assert rows["https://weworkremotely.test/101"].closed_at is None  # aggregators never close by absence

    async def probe(url):
        return (404, url, "")

    from app.pipeline import maintenance as m
    db.info  # keep session alive
    settings_batch = settings.pipeline_link_check_batch
    settings.pipeline_link_check_batch = 50
    try:
        await m.check_links(db, today=TODAY, probe=probe)
    finally:
        settings.pipeline_link_check_batch = settings_batch
    assert (await db.get(AiPipelineJob, rows["https://weworkremotely.test/101"].id)).close_reason == "link dead"


async def test_tc13_role_level_and_exact_tech_filters(db):
    backend = await _list(db, role_family="backend", min_quality=0)
    assert backend and all(j["role_family"] == "backend" for j in backend.values())
    senior = await _list(db, role_level="senior,lead", min_quality=0)
    assert senior and all(j["role_level"] in ("senior", "lead") for j in senior.values())
    java = await _list(db, tech="Java", min_quality=0)
    assert all("JavaScript" not in j["title"] for j in java.values())


async def test_tc14_quality_ranks_direct_detailed_jobs_above_agency_jobs(db):
    everything = await _list(db, min_quality=0)
    best = everything[("Acme", "Senior Backend Engineer")]
    agency = everything[("G2i Inc.", "Java Developer")]
    assert best["quality"] >= 70 and agency["quality"] < 45
    default = await _list(db, min_quality=45)
    assert ("G2i Inc.", "Java Developer") not in default and ("Acme", "Senior Backend Engineer") in default


async def test_tc15_sorting(db):
    async with _client(db) as c:
        best = (await c.get("/api/ai-pipeline/jobs", params={"min_quality": 0, "page_size": 50})).json()["items"]
        newest = (await c.get("/api/ai-pipeline/jobs", params={"min_quality": 0, "page_size": 50, "sort": "newest"})).json()["items"]
    assert [j["quality"] for j in best] == sorted((j["quality"] for j in best), reverse=True)
    assert [j["posted_at"] for j in newest] == sorted((j["posted_at"] for j in newest), reverse=True)


def test_tc16_tech_stack_reflects_requirements():
    stack = {t.name: t for t in analyse("Senior Backend Engineer", LONG)}
    assert stack["Python"].level == "required" and stack["Kubernetes"].level == "preferred"
    assert stack["Python"].percent > stack["Kubernetes"].percent
    assert round(sum(t.percent for t in stack.values()), 1) == 100.0


def test_tc17_engineer_matching_prefers_required_skills_then_lighter_load():
    stack = analyse("Senior Backend Engineer", LONG)
    people = [
        (1, "Nice-to-have only", None, ["Kubernetes"], 0),
        (2, "Python busy", None, ["Python", "Django"], 6),
        (3, "Python free", None, ["Python", "Django"], 1),
    ]
    ranked = suggest_engineers(stack, people)
    assert [e.name for e in ranked[:2]] == ["Python free", "Python busy"]
    assert "PostgreSQL" in ranked[0].missing and ranked[0].matched_required == 2
    assert all(e.name != "Nice-to-have only" or e.match_percent >= 15 for e in ranked)


async def test_tc18_live_data_checks_pass_on_clean_data_and_catch_a_bad_row(db):
    async with _client(db) as c:
        checks = {c_["id"]: c_ for c_ in (await c.get("/api/ai-pipeline/health")).json()}
    failing = {key: item for key, item in checks.items() if not item["passed"] and key != "links_checked"}
    assert not failing, failing
    db.add(AiPipelineJob(company="Bad", title="Backend Engineer", source="Feed", url="https://bad.test/1", posted_at=TODAY,
                         expires_at=TODAY + timedelta(days=5), technologies=[], location="Remote - India", countries=[],
                         excerpt="x", status="new", scope="worldwide", quality=50))
    await db.commit()
    async with _client(db) as c:
        checks = {c_["id"]: c_ for c_ in (await c.get("/api/ai-pipeline/health")).json()}
    assert not checks["us_eligible"]["passed"] and not checks["worldwide_explicit"]["passed"]


@pytest.mark.parametrize(
    "title, keep",
    [
        ("Senior Software Engineer", True),
        ("AI Engineer, Customer Experience", True),
        ("Forward Deployed Engineer", True),
        ("Engineering Manager, Platform", True),
        ("Senior Solutions Engineer", False),
        ("Senior GTM Engineer", False),
        ("Demo Engineer", False),
        ("Technical Support Engineer 3", False),
        ("Developer Advocate", False),
        ("Head of Engineering", False),
        ("Software Engineering Intern", False),
    ],
)
def test_tc10b_customer_facing_sales_and_support_titles_are_not_developer_leads(title, keep):
    from app.pipeline.quality import not_a_lead

    assert (not_a_lead(title, "Acme", "") is None) is keep


def test_tc14b_customer_facing_architects_and_managers_rank_below_hands_on_roles():
    from app.pipeline.quality import score_job

    common = dict(company="Acme", ats="greenhouse", scope="us", description=LONG, technologies=["Python", "AWS", "Docker"],
                  salary=None, posted_at=TODAY)
    engineer = score_job(title="Senior Backend Engineer", **common).score
    architect = score_job(title="Solutions Architect", **common).score
    manager = score_job(title="Engineering Manager", **common).score
    assert engineer > manager > architect


@pytest.mark.parametrize(
    "location, description, scope",
    [
        ("Remote - Anywhere in the World", "This is a fully remote position only open to candidates residing in Canada.", "rejected"),
        ("Remote - Worldwide", "While the position is based in Türkiye, the team operates primarily in the United States.", "rejected"),
        ("Remote - Worldwide", "This role will provide critical EMEA-based operational coverage.", "rejected"),
        ("Remote - Anywhere in the World", "Remote candidates must be in the Eastern or Central time zone.", "us"),
        ("Remote - Anywhere in the World", "The team operates on East/West coast time.", "us"),
        ("Remote - Worldwide", "• Based in Colorado, Hawaii, Illinois or Maryland.", "us"),
        ("Remote - Worldwide", "While the position is Remote Eligible, you must live in a state where Airbnb has a registered entity.", "us"),
        ("Remote - Worldwide", "You'll need to be based in North America and available during core hours.", "us_canada"),
        ("Remote - Worldwide", "The position is remote and available to residents of all countries, except Cuba and Iran.", "worldwide"),
        ("Remote - Worldwide", "We have offices in London; if you are located in the EU see our privacy policy.", "worldwide"),
        ("Remote - Worldwide", "We hire talent from the US and Europe.", "worldwide"),
    ],
)
def test_tc04b_description_decides_the_real_scope_of_a_worldwide_label(location, description, scope):
    from app.pipeline.us_eligibility import classify

    assert classify(location, workplace_type="remote", description=description).scope == scope
