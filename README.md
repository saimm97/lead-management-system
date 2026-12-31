# LeadPro — Lead Management System

A full-stack lead management platform for BD executives, software engineers, managers, and admins.

## Stack

- **Backend:** FastAPI + SQLAlchemy + PostgreSQL + Celery + Redis
- **Frontend:** Next.js 15 + Tailwind CSS + Recharts

## Features

- **Auth & RBAC:** Admin, Manager, BD Executive, Software Engineer roles
- **User onboarding:** Admin-provisioned accounts, BD self-registration with approval, email invite links
- **Leads:** Full CRUD, JD invite tracking, engineer/BD assignment, Phase → Type → Status hierarchy, history
- **Monthly Targets:** Engineer quotas by tech stack with progress tracking
- **Profiles:** Candidate registry with LinkedIn verification and GitHub tracking
- **Issues:** Engineers and BDs log issues; managers triage and resolve
- **Reports:** Dashboard KPIs, weekly/monthly reports with charts, SMTP email delivery
- **Admin:** User management, status config, audit log
- **LLM Agents:** Stub interfaces for lead enrichment and status suggestions

## Architecture

Full write-up with module tables, permissions and improvement suggestions: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · PDF copy: [docs/architecture.pdf](docs/architecture.pdf)

### System context

Four user roles reach one Next.js app, which calls the FastAPI backend. Celery with Redis runs scheduled reports and the daily AI job ingest.

![System context](docs/diagrams/01-system-context.png)

### Backend layers

![Backend layers](docs/diagrams/02-backend-layers.png)

### Frontend

![Frontend](docs/diagrams/03-frontend.png)

### Data model

![Data model: core](docs/diagrams/04-data-model-core.png)

![Data model: accounts and lookups](docs/diagrams/05-data-model-accounts.png)

### Request flow: changing a lead's status

![Request flow](docs/diagrams/06-request-flow.png)

### AI pipeline

![AI pipeline](docs/diagrams/07-ai-pipeline.png)

**How the pipeline works (v2)**

- **Sources.** Every hour Celery runs one pass over all active job sources. There are two kinds:
  - *Company boards* on public ATS APIs: Greenhouse, Lever, Ashby, Workable and Recruitee. About 40 remote-friendly employers are built in, and more can be added from the **Job sources** panel on the AI Pipeline page.
  - *Remote-job aggregators* with open APIs or RSS feeds: RemoteOK, Himalayas, Jobicy, We Work Remotely and Remotive. All are public and keyless.
- **Gate.** A job is stored only if it is a software engineering role, has a real publication date within `PIPELINE_MAX_AGE_DAYS` (30 by default), and is remote and open to US candidates. US-only, US + Canada, worldwide, and European postings that name the US all pass. On-site, hybrid, Canada-only, LATAM, APAC, EU-only and unrecognised locations are rejected. Each run's stats list the rejection reasons.
- **Freshness.** Company boards list every open job, so a job that leaves its board is closed after two missed reads. Aggregator links are re-opened daily, and 404s, redirects to listing pages and "no longer available" pages are closed. Jobicy and Himalayas block bots, so their published expiry dates are used instead. Every run also re-checks open jobs against the current rules and age cap.
- **Duplicates.** The same job (same company and title) found on several sources is stored once. Company boards are read first, so the employer's own link wins.
- **Tech stack.** The full description is stored. Skill shares are weighted by section: the title and requirements count most, responsibilities next, and nice-to-haves least. About-us and benefits text is ignored. Each skill is labelled Required, Mentioned or Nice to have, and the percentages add up to 100.
- **Politeness.** Each source has a minimum fetch interval (45 to 60 minutes, or 6 hours for Remotive). A manual refresh may re-read a board after 15 minutes.

Optionally, to discover boards for the companies in your leads, run this once on a machine with internet access:

```bash
cd backend && python -m app.pipeline.probe
```

### Deployment

![Deployment](docs/diagrams/08-deployment.png)

## Quick Start (one command)

```bash
cp .env.example .env   # then edit .env: set DATABASE_URL password, JWT_SECRET and ADMIN_PASSWORD
docker compose up -d postgres
./scripts/start.sh
```

Then open **http://localhost:3000** and log in as `admin@leadpro.com` with the `ADMIN_PASSWORD` you set in `.env`.

> **Note:** Postgres runs on port **5433** (not 5432) to avoid conflicts with a local PostgreSQL install.

## Manual Start

### Prerequisites

- Docker & Docker Compose
- Node.js 20+ (for local frontend dev)
- Python 3.12+ (for local backend dev)

### Setup

```bash
cp .env.example .env
    docker compose up -d postgres redis
    # Postgres exposed on localhost:5433 (avoids conflict with local PostgreSQL on 5432)
```

### Backend (local)

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/uvicorn app.main:app --reload --port 8000
```

Ensure Postgres is running via Docker on port **5433** before starting the backend.

### Frontend (local)

```bash
cd frontend
yarn install
yarn dev
```

### Full Docker stack

```bash
docker compose up --build
```

- Frontend: http://localhost:3000
- Backend API: http://localhost:8000
- API Docs: http://localhost:8000/docs

## Demo Accounts

| Role | Email | Password |
|------|-------|----------|
| Admin | admin@leadpro.com | admin123 |
| Manager | manager@leadpro.com | manager123 |
| BD | bd@leadpro.com | bd123456 |
| Engineer | engineer@leadpro.com | engineer123 |

## Project Structure

```
lead-management-engine/
├── backend/          # FastAPI Python backend
├── frontend/         # Next.js frontend
├── docker-compose.yml
└── .env.example
```


cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
cd frontend && yarn dev
