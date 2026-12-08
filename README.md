# PromoForge — Intelligent Promotion & Pricing Engine (Aptos P3)

> **Status:** Phases 0–4A Complete (Financial Foundation, Promotion Evaluation Engine, Best-Price Optimizer + Component Decomposition, and PostgreSQL 16 Database Foundation). Phase 5 (HTTP pricing/versioning/redemption APIs & `200 req/s` load verification) remains.

## Overview

PromoForge is a deterministic promotion and pricing engine built for the **Aptos 2027 Intern Hiring Coding Assessment (Problem P3)**. It solves best-price promotion stacking with unit-level exclusivity, versioned rule sets with atomic publishing and historical replay, exact integer line-level discount allocation, and concurrency-safe customer redemption limits.

## Architecture Summary

- **Architecture Style:** Modular monolith with strict separation between pure domain/pricing/financial logic and HTTP/database adapters.
- **Backend:** Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0, Alembic, PostgreSQL 16.
- **Frontend (Optional Enhancement):** React 18, TypeScript, Vite, Tailwind CSS.
- **Verification Harness:** Isolated in `harness/` (data generators, 40-cart golden pack, independent brute-force reference solver, concurrency & load scripts).

## Prerequisites

- Python 3.12+
- Node.js 22+ & npm 10+
- Docker & Docker Compose (for containerized PostgreSQL and multi-replica deployment)

## Environment Configuration

Copy `.env.example` to `.env` and adjust values if needed:

```bash
cp .env.example .env
```

## Running Locally (Development)

### Backend

```bash
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # On Linux/macOS: source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m pytest -v
uvicorn app.main:app --reload --port 8000
```

### Running Tests

```bash
# Start PostgreSQL 16 + run Alembic migrations cleanly
docker compose up -d postgres migrate

# Unit + property + PostgreSQL 16 integration + 2-process concurrency tests
cd backend
.\.venv\Scripts\python.exe -m pytest -v --tb=short

# Note on Windows: if a native PostgreSQL service occupies port 5432, map Docker Postgres cleanly:
#   $env:POSTGRES_PORT="55432"; docker compose up -d postgres migrate
#   $env:DATABASE_URL="postgresql+psycopg2://promoforge:promoforge_dev_password@127.0.0.1:55432/promoforge"
#   .\backend\.venv\Scripts\python.exe -m pytest -v --tb=short
```

### Phase 3 In-Process Benchmarks

```bash
.\backend\.venv\Scripts\python.exe harness\benchmarks\phase3_benchmark.py
```

### Frontend

```bash
cd frontend
npm install
npm test
npm run build
npm run dev
```

### Docker Compose

```bash
docker compose up --build
```

## Documentation

- [Requirements Traceability](docs/REQUIREMENTS_TRACEABILITY.md)
- [Design Document](docs/DESIGN.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Architecture Decision Records](docs/DECISIONS.md)

## Known Limitations & Next Steps

- FastAPI HTTP endpoints (`POST /quotes`, `GET /quotes/{id}/replay`, rule-set publish, redemption reserve/confirm) and `200 req/s` HTTP load verification are scoped for Phase 5.
- All PostgreSQL persistence, immutable snapshots, `clock_timestamp()` transition triggers, GiST 30-day exclusions, and 2-process 200-concurrent redemption tests are implemented and verified in Phase 4A (`backend/app/db/`, `backend/migrations/`).
