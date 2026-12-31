"""Default job sources, created once so the pipeline works out of the box.

Company boards are companies known to hire remote engineers on a public ATS. A slug that no longer exists
answers 404 and the board is switched off automatically on the first run, so a stale entry costs one request.
Admins add or switch off boards from the AI Pipeline page; rows that already exist are never changed here.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.ai_pipeline import PipelineBoard

# Remote-job aggregators with open APIs or RSS feeds.
AGGREGATOR_BOARDS: tuple[tuple[str, str, str], ...] = (
    ("remoteok", "dev", "RemoteOK · dev"),
    ("remoteok", "engineer", "RemoteOK · engineer"),
    ("himalayas", "us", "Himalayas · US-eligible"),
    ("jobicy", "usa:engineering", "Jobicy · USA engineering"),
    ("jobicy", "anywhere:engineering", "Jobicy · worldwide engineering"),
    ("weworkremotely", "remote-programming-jobs", "We Work Remotely · programming"),
    ("weworkremotely", "remote-back-end-programming-jobs", "We Work Remotely · back-end"),
    ("weworkremotely", "remote-front-end-programming-jobs", "We Work Remotely · front-end"),
    ("weworkremotely", "remote-full-stack-programming-jobs", "We Work Remotely · full-stack"),
    ("weworkremotely", "remote-devops-sysadmin-jobs", "We Work Remotely · DevOps"),
    ("remotive", "software-dev", "Remotive · software development"),
    ("workingnomads", "Development", "Working Nomads · development"),
    ("hackernews", "latest", "Hacker News · Who is hiring"),
)

# Sources that need an API key: added only once the key is set in .env.
KEYED_BOARDS: tuple[tuple[str, str, str, str], ...] = (
    ("adzuna", "remote software engineer", "Adzuna · remote software engineer", "adzuna_app_key"),
    ("adzuna", "remote python developer", "Adzuna · remote python developer", "adzuna_app_key"),
)

# Company boards on public ATS APIs (remote-friendly engineering employers).
COMPANY_BOARDS: tuple[tuple[str, str, str], ...] = (
    ("greenhouse", "gitlab", "GitLab"),
    ("greenhouse", "grafanalabs", "Grafana Labs"),
    ("greenhouse", "elastic", "Elastic"),
    ("greenhouse", "mongodb", "MongoDB"),
    ("greenhouse", "twilio", "Twilio"),
    ("greenhouse", "okta", "Okta"),
    ("greenhouse", "coinbase", "Coinbase"),
    ("greenhouse", "dropbox", "Dropbox"),
    ("greenhouse", "reddit", "Reddit"),
    ("greenhouse", "airtable", "Airtable"),
    ("greenhouse", "vercel", "Vercel"),
    ("greenhouse", "datadog", "Datadog"),
    ("greenhouse", "samsara", "Samsara"),
    ("greenhouse", "affirm", "Affirm"),
    ("greenhouse", "gusto", "Gusto"),
    ("greenhouse", "brex", "Brex"),
    ("greenhouse", "chime", "Chime"),
    ("greenhouse", "instacart", "Instacart"),
    ("greenhouse", "pinterest", "Pinterest"),
    ("greenhouse", "lyft", "Lyft"),
    ("greenhouse", "stripe", "Stripe"),
    ("greenhouse", "cloudflare", "Cloudflare"),
    ("greenhouse", "figma", "Figma"),
    ("greenhouse", "discord", "Discord"),
    ("greenhouse", "databricks", "Databricks"),
    ("greenhouse", "robinhood", "Robinhood"),
    ("greenhouse", "airbnb", "Airbnb"),
    ("lever", "plaid", "Plaid"),
    ("lever", "palantir", "Palantir"),
    ("lever", "spotify", "Spotify"),
    ("lever", "mistral", "Mistral AI"),
    ("ashby", "ramp", "Ramp"),
    ("ashby", "notion", "Notion"),
    ("ashby", "linear", "Linear"),
    ("ashby", "openai", "OpenAI"),
    ("ashby", "supabase", "Supabase"),
    ("ashby", "posthog", "PostHog"),
    ("ashby", "zapier", "Zapier"),
    ("ashby", "deel", "Deel"),
    ("ashby", "replit", "Replit"),
    ("ashby", "vanta", "Vanta"),
    ("workable", "huggingface", "Hugging Face"),
    # Added Dec 2026: more remote-friendly US employers (stale slugs switch themselves off).
    ("greenhouse", "webflow", "Webflow"),
    ("greenhouse", "calendly", "Calendly"),
    ("greenhouse", "duolingo", "Duolingo"),
    ("greenhouse", "asana", "Asana"),
    ("greenhouse", "squarespace", "Squarespace"),
    ("greenhouse", "lattice", "Lattice"),
    ("greenhouse", "carta", "Carta"),
    ("greenhouse", "faire", "Faire"),
    ("greenhouse", "flexport", "Flexport"),
    ("greenhouse", "grammarly", "Grammarly"),
    ("greenhouse", "toast", "Toast"),
    ("greenhouse", "betterment", "Betterment"),
    ("greenhouse", "mercury", "Mercury"),
    ("greenhouse", "sezzle", "Sezzle"),
    ("greenhouse", "upstart", "Upstart"),
    ("greenhouse", "nerdwallet", "NerdWallet"),
    ("ashby", "elevenlabs", "ElevenLabs"),
    ("ashby", "runway", "Runway"),
    ("ashby", "clay", "Clay"),
    ("ashby", "sierra", "Sierra"),
    ("ashby", "modal", "Modal"),
    ("ashby", "baseten", "Baseten"),
    ("ashby", "browserbase", "Browserbase"),
    ("ashby", "cursor", "Cursor"),
    ("ashby", "perplexity", "Perplexity"),
)


def configured_boards() -> list[tuple[str, str, str]]:
    rows = list(AGGREGATOR_BOARDS) + list(COMPANY_BOARDS)
    rows += [(ats, slug, company) for ats, slug, company, key in KEYED_BOARDS if getattr(settings, key, "")]
    for token in settings.greenhouse_boards.split(","):
        token = token.strip()
        if token:
            rows.append(("greenhouse", token, token.title()))
    feed_url = (settings.job_feed_url or "").strip()
    # Remotive is already a first-class source; a Remotive feed URL would only duplicate it.
    if feed_url and "remotive." not in feed_url:
        rows.append(("feed", feed_url[:150], "Custom feed"))
    return rows


async def ensure_default_boards(db: AsyncSession) -> int:
    """Insert configured boards that do not exist yet. Returns how many were added."""
    existing = {(ats, slug) for ats, slug in (await db.execute(select(PipelineBoard.ats, PipelineBoard.slug))).all()}
    added = 0
    for ats, slug, company in configured_boards():
        if (ats, slug) in existing:
            continue
        db.add(PipelineBoard(ats=ats, slug=slug, company=company, active=True))
        existing.add((ats, slug))
        added += 1
    if added:
        await db.flush()
    return added
