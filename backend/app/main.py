from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sqlalchemy import text

from app.api.routes import admin, agents, ai_pipeline, auth, calendar, cv, issues, leads, reports, teams, users
from app.api.routes.profiles import profiles_router, targets_router
from app.core.config import settings
from app.core.database import Base, engine
from app.models import auth_token as auth_token_models  # noqa: F401
from app.models import calendar as calendar_models  # noqa: F401
from app.models import ai_pipeline as ai_pipeline_models  # noqa: F401
from app.models import tenant  # noqa: F401
from app.seed import seed_database


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS devsinc_id VARCHAR(50)"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS tenant_id INTEGER REFERENCES tenants(id)"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS manager_type VARCHAR(50)"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS approval_comment TEXT"))
        await conn.execute(text("ALTER TABLE users ADD COLUMN IF NOT EXISTS team_lead_name VARCHAR(255)"))
        await conn.execute(text("ALTER TABLE issues ADD COLUMN IF NOT EXISTS related_engineer_id INTEGER REFERENCES users(id)"))
        await conn.execute(text("ALTER TABLE leads ADD COLUMN IF NOT EXISTS tenant_id INTEGER REFERENCES tenants(id)"))
        await conn.execute(text("ALTER TABLE leads ADD COLUMN IF NOT EXISTS cluster_head_id INTEGER REFERENCES users(id)"))
        await conn.execute(text("ALTER TABLE leads ADD COLUMN IF NOT EXISTS interview_number VARCHAR(50)"))
        await conn.execute(text("ALTER TABLE leads ADD COLUMN IF NOT EXISTS interview_round VARCHAR(100)"))
        await conn.execute(text("ALTER TABLE profiles ADD COLUMN IF NOT EXISTS tenant_id INTEGER REFERENCES tenants(id)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS location VARCHAR(500) DEFAULT ''"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS countries JSON"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS ats VARCHAR(30)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS external_id VARCHAR(100)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS board_id INTEGER REFERENCES pipeline_boards(id)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS scope VARCHAR(20)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMP"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS missed_fetches INTEGER DEFAULT 0"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS closed_at DATE"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS close_reason VARCHAR(100)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS description TEXT"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS salary VARCHAR(200)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS link_checked_at TIMESTAMP"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS link_status INTEGER"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS role_family VARCHAR(20)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS role_level VARCHAR(20)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS quality INTEGER"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS quality_notes JSON"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ALTER COLUMN scope TYPE VARCHAR(30)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS company_key VARCHAR(255)"))
        await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_ai_pipeline_jobs_company_key ON ai_pipeline_jobs (company_key)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS publisher VARCHAR(100)"))
        await conn.execute(text("ALTER TABLE ai_pipeline_jobs ADD COLUMN IF NOT EXISTS applicants INTEGER"))
    # Jobs stored before company grouping existed have no company_key; fill it so grouping,
    # the per-company cap and the companies view work straight away instead of after the next refresh.
    try:
        from app.pipeline.companies import company_key

        async with engine.begin() as conn:
            rows = (await conn.execute(text("SELECT id, company FROM ai_pipeline_jobs WHERE company_key IS NULL"))).all()
            for job_id, company in rows:
                await conn.execute(text("UPDATE ai_pipeline_jobs SET company_key = :k WHERE id = :i"),
                                   {"k": company_key(company or "") or "unknown", "i": job_id})
            await conn.execute(text(
                "UPDATE ai_pipeline_jobs SET location = 'Remote - United States', scope = 'us' "
                "WHERE ats = 'jsearch' AND location IN ('Remote - Anywhere', 'Anywhere', 'Remote')"
            ))
            if rows:
                print(f"[startup] filled company_key on {len(rows)} jobs")
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] company_key backfill skipped (non-fatal): {exc}")
    # Seeding is best-effort demo data — never let it crash startup.
    try:
        await seed_database()
    except Exception as exc:  # noqa: BLE001
        print(f"[startup] seed_database skipped (non-fatal): {exc}")
    yield


app = FastAPI(title="LeadPro API", version="0.1.0", lifespan=lifespan)

# Build the allowed-origins list from env (CORS_ORIGINS is comma-separated) plus the
# configured frontend URL, so the deployed frontend can call the API.
_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
if settings.frontend_url and settings.frontend_url not in _origins:
    _origins.append(settings.frontend_url)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_origin_regex=settings.cors_origin_regex or None,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api")
app.include_router(users.router, prefix="/api")
app.include_router(leads.router, prefix="/api")
app.include_router(profiles_router, prefix="/api")
app.include_router(targets_router, prefix="/api")
app.include_router(issues.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(teams.router, prefix="/api")
app.include_router(admin.router, prefix="/api")
app.include_router(agents.router, prefix="/api")
app.include_router(calendar.router, prefix="/api")
app.include_router(cv.router, prefix="/api")
app.include_router(ai_pipeline.router, prefix="/api")


@app.get("/")
async def root():
    return {"service": "LeadPro API", "status": "ok", "docs": "/docs", "health": "/api/health"}


@app.get("/api/health")
async def health():
    return {"status": "ok"}
