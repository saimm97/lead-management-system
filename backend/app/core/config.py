from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT_DIR / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE), extra="ignore")

    database_url: str = "postgresql+asyncpg://leadpro:leadpro@localhost:5433/leadpro"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = "change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 7
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    from_email: str = "reports@yourcompany.com"
    llm_api_key: str = ""
    # OpenAI-compatible endpoint. Zhipu GLM default; override LLM_BASE_URL/LLM_MODEL as needed.
    llm_base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    llm_model: str = "glm-4.5"
    # AI Pipeline. Empty feed URL skips the daily load. Empty embedding model
    # still stores jobs; the page then sorts by newest instead of similarity.
    job_feed_url: str = ""
    # Public Greenhouse board tokens, fetched with the daily job feed.
    greenhouse_boards: str = "stripe,gitlab,airbnb,cloudflare,figma,discord,databricks,robinhood"
    # Only jobs posted within this many days are stored or shown. Older ones are closed.
    pipeline_max_age_days: int = 30
    pipeline_close_after_misses: int = 2
    # Create the built-in job sources (aggregators and company boards) on the first run.
    pipeline_seed_defaults: bool = True
    # How often the scheduler runs the pipeline (minutes). Each board also has its own minimum interval.
    pipeline_schedule_minutes: int = 60
    # Pages read from paged aggregators (Himalayas) per run.
    pipeline_aggregator_max_pages: int = 10
    # Link check: posting URLs opened per run, and how often one job is re-checked (hours).
    pipeline_link_check_batch: int = 150
    pipeline_link_recheck_hours: int = 24
    # Startup discovery: YC list re-read every N hours; startups probed for a job board per run.
    pipeline_yc_sync_hours: int = 24
    pipeline_discovery_batch: int = 40
    pipeline_refresh_backend: str = "background"  # background | celery
    pipeline_refresh_cooldown_seconds: int = 300
    pipeline_run_stale_seconds: int = 1800
    # Optional job sources that need a key. Leave blank to skip them.
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    rapidapi_key: str = ""  # JSearch on RapidAPI (Google for Jobs: LinkedIn, Indeed, Glassdoor)
    # JSearch through OpenWeb Ninja (preferred). Free plan: 200 requests a month, fetched by button only.
    jsearch_api_key: str = ""
    jsearch_url: str = "https://api.openwebninja.com/jsearch/search-v2"
    jsearch_monthly_limit: int = 200
    jsearch_cooldown_hours: float = 4
    # Bright Data Scraper API (LinkedIn / Indeed / Glassdoor jobs). Billed per delivered record; the free tier
    # is 5,000 credits a month, so we stop at brightdata_monthly_limit and keep the rest as a safety margin.
    brightdata_api_key: str = ""
    brightdata_monthly_limit: int = 4500
    brightdata_run_hours: float = 8
    brightdata_per_query: int = 8
    brightdata_wait_minutes: int = 20
    llm_embedding_model: str = ""
    llm_embedding_dim: int = 1536
    admin_email: str = "admin@leadpro.com"
    admin_password: str = "admin123"
    admin_name: str = "System Admin"
    frontend_url: str = "http://localhost:3000"
    # Comma-separated allowed origins for CORS (add your deployed frontend URL).
    cors_origins: str = "http://localhost:3000"
    # Optional regex to allow dynamic origins, e.g. Vercel previews: https://.*\.vercel\.app
    cors_origin_regex: str = ""

    # Google Calendar OAuth (leave blank to disable the integration)
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/calendar/callback"


settings = Settings()
