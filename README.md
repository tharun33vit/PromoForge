# PromoForge — Intelligent Promotion & Pricing Engine (Aptos P3)

> **Status:** Phase 0 (Repository, Infrastructure & Requirements Traceability). Core pricing, optimization, and versioning engines will be implemented in Phases 1–5.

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

Health check: `GET http://localhost:8000/api/v1/health`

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

## Known Limitations (Current Phase)

- Phase 0 contains only the verified project skeleton, health endpoint, Docker Compose deployment, and requirements traceability. Domain, pricing, optimization, and versioning logic will be implemented in Phases 1–5.
