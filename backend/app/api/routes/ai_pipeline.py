import re
from datetime import date, datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_roles
from app.core.enums import UserRole
from app.core.config import settings
from app.models.ai_pipeline import AiPipelineJob, PipelineBoard, PipelineRun
from app.models.user import User
from app.pipeline import refresh as refresh_service
from app.pipeline.skills import matched_terms
from app.pipeline.sources import SOURCES
from app.services.ai_pipeline import (
    JobNotAcceptable,
    JobNotFound,
    ListFilters,
    accept_job,
    country_options,
    job_detail,
    job_detail_for_lead,
    list_jobs,
)

router = APIRouter(prefix="/ai-pipeline", tags=["ai-pipeline"])

_ROLES = (UserRole.ADMIN, UserRole.MANAGER, UserRole.BD)


class AiJobOut(BaseModel):
    id: int
    company: str
    title: str
    source: str
    url: str
    posted_at: date
    expires_at: date | None
    technologies: list[str]
    location: str = ""
    countries: list[str] = []
    excerpt: str
    status: str
    lead_id: int | None
    score: float | None = None
    scope: str | None = None
    salary: str | None = None
    ats: str | None = None
    role_family: str | None = None
    role_level: str | None = None
    quality: int | None = None
    quality_notes: list[str] = []
    company_key: str | None = None
    publisher: str | None = None
    applicants: int | None = None
    company_open_jobs: int = 1  # jobs this company has in the current filtered list


class AiJobPage(BaseModel):
    items: list[AiJobOut]
    total: int
    companies: int = 0
    page: int
    page_size: int


class AcceptOut(BaseModel):
    job_id: int
    lead_id: int
    created: bool


class TechShareOut(BaseModel):
    name: str
    mentions: int
    percent: float
    level: str = "mentioned"  # required | preferred | mentioned


class EngineerSuggestionOut(BaseModel):
    id: int
    name: str
    devsinc_id: str | None
    match_percent: float
    technologies: list[str]
    missing: list[str] = []
    matched_required: int = 0
    required_total: int = 0
    active_leads: int = 0


class AiJobDetail(AiJobOut):
    tech_stack: list[TechShareOut]
    suggested_engineers: list[EngineerSuggestionOut]
    description: str = ""
    # Exact words in the description that were read as technologies, for highlighting.
    tech_terms: list[str] = []
    closed_at: date | None = None
    close_reason: str | None = None
    link_checked_at: datetime | None = None
    link_status: int | None = None


class CountryList(BaseModel):
    countries: list[str]


def _job_out(job, score: float | None, company_jobs: int = 1) -> AiJobOut:
    return AiJobOut(
        id=job.id,
        company=job.company,
        title=job.title,
        source=job.source,
        url=job.url,
        posted_at=job.posted_at,
        expires_at=job.expires_at,
        technologies=list(job.technologies or []),
        location=job.location or "",
        countries=list(job.countries or []),
        excerpt=job.excerpt or "",
        status=job.status,
        lead_id=job.lead_id,
        score=None if score is None else round(score, 4),
        scope=job.scope,
        salary=job.salary,
        ats=job.ats,
        role_family=job.role_family,
        role_level=job.role_level,
        quality=job.quality,
        quality_notes=list(job.quality_notes or []),
        company_key=job.company_key,
        publisher=job.publisher,
        applicants=job.applicants,
        company_open_jobs=company_jobs,
    )


@router.get("/jobs", response_model=AiJobPage)
async def get_jobs(
    source: str | None = None,
    tech: str | None = None,
    country: str | None = Query(None, max_length=80),
    posted_within_days: int | None = Query(None, ge=1, le=365),
    include_expired: bool = False,
    q: str | None = Query(None, max_length=300),
    scope: str | None = Query(None, max_length=120, pattern=r"^[a-z_,]*$"),
    role_family: str | None = Query(None, max_length=120, pattern=r"^[a-z_,]*$"),
    role_level: str | None = Query(None, max_length=120, pattern=r"^[a-z_,]*$"),
    min_quality: int | None = Query(None, ge=0, le=100),
    sort: str = Query("quality", pattern=r"^(quality|newest)$"),
    company: str | None = Query(None, max_length=255),
    per_company: int = Query(0, ge=0, le=50),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    _: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    filters = ListFilters(
        source=source,
        tech=tech,
        country=country,
        posted_within_days=posted_within_days,
        include_expired=include_expired,
        q=q,
        scope=scope,
        role_family=role_family,
        role_level=role_level,
        min_quality=min_quality,
        sort=sort,
        company=company,
        per_company=per_company,
        page=page,
        page_size=page_size,
    )
    listing = await list_jobs(db, filters)
    return AiJobPage(
        items=[_job_out(job, score, count) for job, score, count in listing.rows],
        total=listing.total,
        companies=listing.companies,
        page=page,
        page_size=page_size,
    )


def _detail_out(match) -> AiJobDetail:
    base = _job_out(match.job, None)
    return AiJobDetail(
        **base.model_dump(),
        tech_stack=[
            TechShareOut(name=item.name, mentions=item.mentions, percent=item.percent, level=item.level)
            for item in match.tech_stack
        ],
        suggested_engineers=[
            EngineerSuggestionOut(
                id=item.id,
                name=item.name,
                devsinc_id=item.devsinc_id,
                match_percent=item.match_percent,
                technologies=item.technologies,
                missing=item.missing,
                matched_required=item.matched_required,
                required_total=item.required_total,
                active_leads=item.active_leads,
            )
            for item in match.suggested_engineers
        ],
        description=match.job.description or match.job.excerpt or "",
        tech_terms=matched_terms(match.job.title or "", match.job.description or match.job.excerpt or ""),
        closed_at=match.job.closed_at,
        close_reason=match.job.close_reason,
        link_checked_at=match.job.link_checked_at,
        link_status=match.job.link_status,
    )


class FilterOptions(BaseModel):
    role_families: dict[str, str]
    role_levels: dict[str, str]


@router.get("/filter-options", response_model=FilterOptions)
async def filter_options(_: User = Depends(require_roles(*_ROLES))):
    from app.pipeline.quality import FAMILY_LABELS, LEVEL_LABELS

    return FilterOptions(role_families=FAMILY_LABELS, role_levels=LEVEL_LABELS)


@router.get("/countries", response_model=CountryList)
async def get_countries(_: User = Depends(require_roles(*_ROLES))):
    return CountryList(countries=country_options())


@router.get("/jobs/{job_id}", response_model=AiJobDetail)
async def get_job(
    job_id: int,
    _: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    try:
        match = await job_detail(db, job_id)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None
    return _detail_out(match)


@router.get("/leads/{lead_id}", response_model=AiJobDetail)
async def get_job_for_lead(
    lead_id: int,
    _: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    try:
        match = await job_detail_for_lead(db, lead_id)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None
    return _detail_out(match)


@router.post("/jobs/{job_id}/accept", response_model=AcceptOut)
async def accept_pipeline_job(
    job_id: int,
    user: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await accept_job(db, job_id, user)
    except JobNotFound:
        raise HTTPException(status_code=404, detail="Job not found") from None
    except JobNotAcceptable as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return AcceptOut(job_id=result.job_id, lead_id=result.lead_id, created=result.created)


# ---- Refresh Pipeline -------------------------------------------------------------------------


class RunOut(BaseModel):
    id: int
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    triggered_by: str | None = None
    stats: dict | None = None
    error: str | None = None


class RefreshStatus(BaseModel):
    can_refresh: bool
    running: RunOut | None
    last_run: RunOut | None
    cooldown_seconds: int


async def _run_out(db: AsyncSession, runs: list[PipelineRun]) -> list[RunOut]:
    ids = {r.triggered_by_id for r in runs if r.triggered_by_id}
    names: dict[int, str] = {}
    if ids:
        rows = await db.execute(select(User.id, User.full_name).where(User.id.in_(ids)))
        names = {row[0]: row[1] for row in rows}
    return [
        RunOut(
            id=r.id,
            trigger=r.trigger,
            status=r.status,
            started_at=r.started_at,
            finished_at=r.finished_at,
            triggered_by=names.get(r.triggered_by_id) if r.triggered_by_id else None,
            stats=r.stats,
            error=r.error,
        )
        for r in runs
    ]


def require_refresh_access(user: User = Depends(get_current_user)) -> User:
    if not refresh_service.can_refresh(user):
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    return user


def _session_factory(db: AsyncSession):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(db.bind, expire_on_commit=False)


def _dispatch(background: BackgroundTasks, run_id: int, db: AsyncSession) -> None:
    """Celery when configured and reachable, otherwise a FastAPI background task."""
    if settings.pipeline_refresh_backend == "celery":
        try:
            from app.tasks.celery_app import celery_app

            celery_app.send_task("app.pipeline.refresh_run", args=[run_id])
            return
        except Exception:  # broker down: fall back so the button still works
            pass
    background.add_task(refresh_service.execute_run, run_id, _session_factory(db))


@router.get("/refresh/status", response_model=RefreshStatus)
async def refresh_status(user: User = Depends(require_roles(*_ROLES)), db: AsyncSession = Depends(get_db)):
    running = await refresh_service.current_run(db)
    last = await refresh_service.latest_run(db)
    await db.commit()
    out = await _run_out(db, [r for r in (running, last) if r is not None])
    by_id = {r.id: r for r in out}
    return RefreshStatus(
        can_refresh=refresh_service.can_refresh(user),
        running=by_id.get(running.id) if running else None,
        last_run=by_id.get(last.id) if last else None,
        cooldown_seconds=await refresh_service.cooldown_remaining(db),
    )


@router.get("/refresh/runs", response_model=list[RunOut])
async def refresh_runs(
    limit: int = Query(10, ge=1, le=50),
    _: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    rows = await db.execute(select(PipelineRun).order_by(PipelineRun.id.desc()).limit(limit))
    return await _run_out(db, list(rows.scalars().all()))


@router.post("/refresh", response_model=RunOut, status_code=202)
async def refresh_pipeline(
    background: BackgroundTasks,
    user: User = Depends(require_refresh_access),
    db: AsyncSession = Depends(get_db),
):
    try:
        run = await refresh_service.start_run(db, user.id, refresh_service.MANUAL)
    except refresh_service.RefreshBlocked as blocked:
        if blocked.run is not None:
            raise HTTPException(status_code=409, detail="A refresh is already running") from None
        raise HTTPException(
            status_code=429,
            detail=f"Refreshed recently. Try again in {blocked.retry_after} seconds.",
            headers={"Retry-After": str(blocked.retry_after)},
        ) from None
    _dispatch(background, run.id, db)
    return (await _run_out(db, [run]))[0]


# ---- Job sources and boards -------------------------------------------------------------------


class SourceOut(BaseModel):
    key: str
    label: str
    kind: str
    homepage: str
    api: str
    note: str
    min_interval_minutes: int
    slug_hint: str
    boards_total: int
    boards_active: int
    boards_failing: int
    open_jobs: int
    last_checked_at: datetime | None


class BoardOut(BaseModel):
    id: int
    ats: str
    source: str
    slug: str
    company: str
    active: bool
    last_checked_at: datetime | None
    last_complete_at: datetime | None
    last_error: str | None
    consecutive_failures: int
    job_count: int
    open_jobs: int = 0


class BoardIn(BaseModel):
    ats: str = Field(min_length=2, max_length=30)
    slug: str = Field(min_length=1, max_length=150)
    company: str = Field(default="", max_length=255)


class BoardPatch(BaseModel):
    active: bool


def _open_job_filter(today: date):
    return (
        AiPipelineJob.closed_at.is_(None),
        or_(AiPipelineJob.expires_at.is_(None), AiPipelineJob.expires_at >= today),
    )


async def _open_counts(db: AsyncSession, column) -> dict:
    today = date.today()
    rows = await db.execute(select(column, func.count()).where(*_open_job_filter(today)).group_by(column))
    return {key: count for key, count in rows.all()}


@router.get("/sources", response_model=list[SourceOut])
async def list_sources(_: User = Depends(require_roles(*_ROLES)), db: AsyncSession = Depends(get_db)):
    """Every job source the pipeline can read, with its boards and how many open jobs it supplies."""
    boards = (await db.execute(select(PipelineBoard))).scalars().all()
    by_ats = await _open_counts(db, AiPipelineJob.ats)
    out: list[SourceOut] = []
    for key, info in SOURCES.items():
        mine = [b for b in boards if b.ats == key]
        if key == "feed" and not mine:
            continue
        checked = [b.last_checked_at for b in mine if b.last_checked_at]
        out.append(
            SourceOut(
                key=key,
                label=info.label,
                kind=info.kind,
                homepage=info.homepage,
                api=info.api,
                note=info.note,
                min_interval_minutes=info.min_interval_minutes,
                slug_hint=info.slug_hint,
                boards_total=len(mine),
                boards_active=sum(1 for b in mine if b.active),
                boards_failing=sum(1 for b in mine if b.active and b.consecutive_failures > 0),
                open_jobs=by_ats.get(key, 0),
                last_checked_at=max(checked) if checked else None,
            )
        )
    return out


@router.get("/boards", response_model=list[BoardOut])
async def list_boards(
    ats: str | None = Query(None, max_length=30),
    _: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    query = select(PipelineBoard).order_by(PipelineBoard.ats, PipelineBoard.company)
    if ats:
        query = query.where(PipelineBoard.ats == ats)
    boards = (await db.execute(query)).scalars().all()
    counts = await _open_counts(db, AiPipelineJob.board_id)
    return [_board_out(b, counts.get(b.id, 0)) for b in boards]


def _board_out(board: PipelineBoard, open_jobs: int = 0) -> BoardOut:
    info = SOURCES.get(board.ats)
    return BoardOut(
        id=board.id,
        ats=board.ats,
        source=info.label if info else board.ats,
        slug=board.slug,
        company=board.company,
        active=board.active,
        last_checked_at=board.last_checked_at,
        last_complete_at=board.last_complete_at,
        last_error=board.last_error,
        consecutive_failures=board.consecutive_failures,
        job_count=board.job_count,
        open_jobs=open_jobs,
    )


_SLUG_FROM_URL = re.compile(
    r"(?:boards(?:-api)?\.greenhouse\.io/(?:v1/boards/)?|job-boards\.greenhouse\.io/|jobs\.lever\.co/|"
    r"jobs\.ashbyhq\.com/|apply\.workable\.com/)([A-Za-z0-9_.-]+)|https?://([A-Za-z0-9-]+)\.recruitee\.com",
    re.I,
)


@router.post("/boards", response_model=BoardOut, status_code=201)
async def add_board(body: BoardIn, _: User = Depends(require_refresh_access), db: AsyncSession = Depends(get_db)):
    """Add a company board (or an aggregator feed). A careers-page URL is accepted in place of the slug."""
    if body.ats not in SOURCES or body.ats == "feed":
        raise HTTPException(status_code=422, detail="Unknown source")
    slug = body.slug.strip()
    found = _SLUG_FROM_URL.search(slug)
    if found:
        slug = found.group(1) or found.group(2)
    slug = slug.strip("/ ")
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,150}", slug):
        raise HTTPException(status_code=422, detail="Use the board name from the careers URL, e.g. gitlab")
    exists = await db.scalar(select(PipelineBoard).where(PipelineBoard.ats == body.ats, PipelineBoard.slug == slug))
    if exists:
        exists.active = True
        if body.company.strip():
            exists.company = body.company.strip()
        await db.commit()
        return _board_out(exists)
    board = PipelineBoard(ats=body.ats, slug=slug, company=body.company.strip() or slug.replace("-", " ").title(), active=True)
    db.add(board)
    await db.commit()
    await db.refresh(board)
    return _board_out(board)


@router.patch("/boards/{board_id}", response_model=BoardOut)
async def update_board(
    board_id: int, body: BoardPatch, _: User = Depends(require_refresh_access), db: AsyncSession = Depends(get_db)
):
    board = await db.get(PipelineBoard, board_id)
    if board is None:
        raise HTTPException(status_code=404, detail="Board not found")
    board.active = body.active
    if body.active:
        board.consecutive_failures = 0
        board.last_error = None
    await db.commit()
    return _board_out(board)


# ---- Live data checks -------------------------------------------------------------------------


class CheckOut(BaseModel):
    id: str
    title: str
    passed: bool
    failing: int
    total: int
    examples: list[int]
    detail: str = ""


@router.get("/health", response_model=list[CheckOut])
async def data_checks(_: User = Depends(require_roles(*_ROLES)), db: AsyncSession = Depends(get_db)):
    """Rules every open job must meet (fresh, US-eligible, explicit worldwide, no duplicates ...)."""
    from app.pipeline.health import run_checks

    return [CheckOut(**check.__dict__) for check in await run_checks(db)]


# ---- Companies --------------------------------------------------------------------------------


class CompanyOut(BaseModel):
    key: str
    name: str
    jobs: int
    best_quality: int | None
    newest: date | None
    families: dict[str, int]
    sources: list[str]
    is_startup: bool
    startup_reason: str | None
    team_size: int | None
    website: str | None
    competition: str


class CompanyPage(BaseModel):
    items: list[CompanyOut]
    total: int
    page: int
    page_size: int


@router.get("/companies", response_model=CompanyPage)
async def get_companies(
    source: str | None = None,
    tech: str | None = None,
    posted_within_days: int | None = Query(None, ge=1, le=365),
    include_expired: bool = False,
    q: str | None = Query(None, max_length=300),
    scope: str | None = Query(None, max_length=120, pattern=r"^[a-z_,]*$"),
    role_family: str | None = Query(None, max_length=120, pattern=r"^[a-z_,]*$"),
    role_level: str | None = Query(None, max_length=120, pattern=r"^[a-z_,]*$"),
    min_quality: int | None = Query(None, ge=0, le=100),
    name: str | None = Query(None, max_length=120),
    sort: str = Query("quality", pattern=r"^(quality|jobs|newest|fewest)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=500),
    _: User = Depends(require_roles(*_ROLES)),
    db: AsyncSession = Depends(get_db),
):
    """Jobs matching the filters, one row per company (Group by company view and the company filter)."""
    from app.services.ai_pipeline import list_companies

    filters = ListFilters(
        source=source, tech=tech, posted_within_days=posted_within_days, include_expired=include_expired,
        q=q, scope=scope, role_family=role_family, role_level=role_level,
        min_quality=min_quality, page=page, page_size=page_size,
    )
    items, total = await list_companies(db, filters, sort=sort, name=name)
    return CompanyPage(items=[CompanyOut(**item.__dict__) for item in items], total=total, page=page, page_size=page_size)


# ---- JSearch button ---------------------------------------------------------------------------


@router.get("/jsearch/status")
async def jsearch_status(_: User = Depends(require_roles(*_ROLES)), db: AsyncSession = Depends(get_db)):
    """Budget for the "Fetch from JSearch" button: requests used this month and when the next click is allowed."""
    from app.pipeline import jsearch_quota

    return await jsearch_quota.status(db)


@router.post("/jsearch/fetch")
async def jsearch_fetch(_: User = Depends(require_refresh_access), db: AsyncSession = Depends(get_db)):
    """One JSearch request (LinkedIn, Indeed, Glassdoor ... via Google for Jobs). Locked for a few hours after each use."""
    from app.pipeline import jsearch_quota

    try:
        return await jsearch_quota.run_fetch(db)
    except jsearch_quota.QuotaBlocked as blocked:
        headers = {"Retry-After": str(blocked.retry_after)} if blocked.retry_after else None
        raise HTTPException(status_code=429 if blocked.retry_after else 409, detail=blocked.reason, headers=headers) from None


# ---- Bright Data (LinkedIn, Indeed, Glassdoor) -------------------------------------------------


@router.get("/brightdata/status")
async def brightdata_status(_: User = Depends(require_roles(*_ROLES)), db: AsyncSession = Depends(get_db)):
    """Monthly record budget and the last Bright Data run."""
    from app.pipeline import brightdata_quota

    return await brightdata_quota.status(db)


@router.post("/brightdata/fetch", status_code=202)
async def brightdata_fetch(_: User = Depends(require_refresh_access), db: AsyncSession = Depends(get_db)):
    """Start a Bright Data run now (it runs in the background and takes a few minutes)."""
    from app.pipeline import brightdata_quota
    from app.tasks.celery_app import celery_app

    state = await brightdata_quota.status(db)
    if not state["configured"]:
        raise HTTPException(status_code=409, detail="Bright Data is not set up: add BRIGHTDATA_API_KEY to .env")
    if state["running"]:
        raise HTTPException(status_code=409, detail="A Bright Data run is already in progress")
    if state["left"] <= 0:
        raise HTTPException(status_code=409, detail="This month's Bright Data records are used up")
    if state["retry_after"] and not state["pending"]:
        raise HTTPException(status_code=429, detail="Bright Data ran recently", headers={"Retry-After": str(state["retry_after"])})
    celery_app.send_task("app.pipeline.brightdata_run", kwargs={"force": True})
    return {"queued": True, "budget": state["next_run_budget"]}


@router.get("/brightdata/snapshot/{snapshot_id}/sample")
async def brightdata_snapshot_sample(snapshot_id: str, _: User = Depends(require_refresh_access)):
    """Field names and a few values from a delivered snapshot (re-downloading is free). For checking parsing."""
    from app.pipeline.sources import brightdata

    try:
        if snapshot_id in brightdata.DATASETS:  # "linkedin" / "indeed" / "glassdoor": newest ready snapshot
            import httpx

            async with httpx.AsyncClient(timeout=30) as client:
                listing = await client.get(f"{brightdata.API}/snapshots", headers=brightdata._headers(),
                                           params={"dataset_id": brightdata.DATASETS[snapshot_id].dataset_id, "status": "ready"})
            items = listing.json() if listing.status_code == 200 else []
            if not items:
                return {"error": f"no ready snapshot: HTTP {listing.status_code} {listing.text[:200]}"}
            items = sorted(items, key=lambda x: str(x.get("created") or ""), reverse=True)
            snapshot_id = items[0].get("id") or items[0].get("snapshot_id")
        records = await brightdata.download(snapshot_id) or []
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"[:400]}
    keep = ("job_title", "company_name", "job_location", "job_workplace_type", "remote", "work_setting", "job_type",
            "job_employment_type", "job_num_applicants", "job_posted_time", "job_posted_date", "discovery_input",
            "country_code", "location", "is_remote", "date_posted", "salary_formatted", "jobid", "job_overview")
    return {
        "snapshot": snapshot_id,
        "count": len(records),
        "fields": sorted({k for r in records[:20] if isinstance(r, dict) for k in r}),
        "sample": [{k: (str(r.get(k))[:160] if r.get(k) is not None else None) for k in keep if k in r} for r in records[:6] if isinstance(r, dict)],
    }
