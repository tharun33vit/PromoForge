# PromoForge — Promotion & Pricing Engine (Aptos P3)

> **Assessment:** Aptos Intern Hiring 2027 — Problem P3 (`Promotion and pricing engine with best-price stacking`).

### GitHub Repository

- **Repository:** [https://github.com/tharun33vit/PromoForge](https://github.com/tharun33vit/PromoForge)
- **Branch:** `master`
- **Development History:** [https://github.com/tharun33vit/PromoForge/commits/master/](https://github.com/tharun33vit/PromoForge/commits/master/)

---

## 1. Overview & Architecture

PromoForge addresses the multi-branch promotion pricing problem: computing the mathematically lowest valid cart total deterministically under non-stackable rules, exclusivity groups, Buy-X-Get-Y, bundles, order spend thresholds, Nth-visit eligibility, and cross-branch once-per-30-days customer limits while preserving immutable audit history, historical quote replay, and exact largest-remainder refund allocations.

### Architecture & Technology Stack
- **Modular Monolith Boundaries:**
  - **Frontend (`frontend/`):** React 18, TypeScript (strict mode), Vite 5, Tailwind CSS 3 operator console served behind `nginx:1.27-alpine` ([frontend/nginx.conf](frontend/nginx.conf)) with SPA history fallback and `/api/` reverse proxying.
  - **HTTP API (`backend/app/api/`, `backend/app/main.py`):** Thin FastAPI v1 routes, Pydantic v2 (`extra="forbid"`), sanitized `ErrorResponse` handlers, and lifespan management.
  - **Application Services (`backend/app/services/`):** `RuleSetService`, `PricingService`, `QuoteService`, `RedemptionService`, and copy-on-write `RuleSetSnapshotCache`. `PricingService.price_cart()` pins an immutable snapshot and closes DB sessions before starting CPU optimization.
  - **Pure Core (`backend/app/domain/`, `backend/app/financial/`, `backend/app/engine/`):** Zero FastAPI or SQLAlchemy imports. Enforces integer minor units (`ROUND_HALF_UP`), largest-remainder allocation (`ties to last line`), bounded candidate generation, exact Branch-and-Bound, and guarded component decomposition.
  - **Persistence (`backend/app/db/`, `backend/migrations/`):** PostgreSQL 16 + SQLAlchemy 2.0 + Alembic (`20261208_0001`), immutability triggers, advisory locks (`pg_advisory_xact_lock`), `btree_gist` 30-day exclusions, `clock_timestamp()` triggers, and `SKIP LOCKED` expiry sweeper.
  - **Verification Harness (`harness/`):** Standalone 40-cart golden pack, independent brute-force solver, determinism checker, mid-load version/replay script, 2-process concurrency worker, and engine/HTTP benchmarks.

Further architectural details and data-model design live in [Technical Design Document](docs/TECHNICAL_DESIGN.md).

---

## 2. Prerequisites & Environment Configuration

### Prerequisites
- **Docker & Docker Compose v2** (recommended for full-stack execution)
- **Python 3.12+** (local backend tests and standalone harness scripts)
- **Node.js 22+ & npm** (local frontend tests and Vite builds)
- **PostgreSQL 16** (provided cleanly by `postgres:16-alpine` in `docker-compose.yml`)

### Configuration & Security Notes
Create a local `.env` from [.env.example](.env.example) (development placeholders only — **never commit `.env` or real secrets**):

```bash
cp .env.example .env
```

| Variable | Default | Purpose |
|---|---|---|
| `APP_NAME` / `APP_ENV` / `DEBUG` | `PromoForge` / `development` / `true` | Service metadata & environment mode |
| `POSTGRES_USER` / `POSTGRES_DB` | `promoforge` | Container PostgreSQL user and database |
| `POSTGRES_PASSWORD` | `promoforge_dev_password` | Local development DB password (override outside local dev) |
| `POSTGRES_PORT` | `5432` | Host port mapped to PG 16 (`55432` avoids native local Postgres) |
| `DATABASE_URL` | `postgresql+psycopg2://promoforge:promoforge_dev_password@localhost:5432/promoforge` | Host-side SQLAlchemy URL (`docker-compose.yml` points containers to `@postgres:5432`) |
| `OPTIMIZER_SEARCH_BUDGET` | `10000` | Default Branch-and-Bound node budget |
| `RULE_CACHE_REFRESH_INTERVAL_SECONDS` | `2.0` | In-process snapshot cache refresh interval |
| `DEFAULT_REDEMPTION_TTL_SECONDS` | `900` | Default 30-day reservation hold TTL (seconds) |
| `SWEEPER_ENABLED` / `SWEEPER_INTERVAL_SECONDS` | `true` / `60.0` | Background `SKIP LOCKED` expired-hold reaper |
| `VITE_API_BASE_URL` | `http://localhost:8000/api/v1` | Build-time frontend API base URL |

---

## 3. Docker Compose Startup & Migrations

```bash
# Build images, run PostgreSQL 16, apply Alembic migrations automatically, start backend & frontend
docker compose up --build -d --wait

# Check container health and verify migration revision (20261208_0001)
docker compose ps
docker compose exec backend alembic current

# Clean shutdown preserving persistent postgres_data volume
docker compose down
```

If host port `5432` is already occupied by a local PostgreSQL service:

```powershell
# Windows PowerShell
$env:POSTGRES_PORT="55432"; docker compose up --build -d --wait
```

```bash
# Linux / macOS
POSTGRES_PORT=55432 docker compose up --build -d --wait
```

---

## 4. Access URLs, Health Probes & Workflow

### Service Endpoints
- **Frontend Operator Console:** `http://localhost:5173`
  - `/` (Overview), `/rule-sets` (Catalog & Creation), `/rule-sets/{code}` (Draft Editor & Versions), `/pricing` (Pricing Simulator, Trace & Replay), `/redemptions` (Eligibility / Reserve / Confirm / Release), `/system-status`
- **Backend API & Docs:** `http://localhost:8000`
  - Swagger UI: `http://localhost:8000/docs` | ReDoc: `http://localhost:8000/redoc` | OpenAPI JSON: `http://localhost:8000/openapi.json`
- **Health & Readiness Probes:**
  - `GET /api/v1/health` — Liveness probe (`200`, DB status, sweeper flags, cached rule-set count)
  - `GET /api/v1/ready` — Readiness gate (`200` when PostgreSQL responds; sanitized `503` otherwise; used by Compose healthcheck)

### Sample End-to-End Pricing & Redemption Workflow
1. Create a rule set (`POST /api/v1/rule-sets`) and save draft rules across the 6 types (`PUT /api/v1/rule-sets/{code}/draft` with `expected_revision`).
2. Publish an immutable snapshot (`POST /api/v1/rule-sets/{code}/publish`).
3. Price a multi-line cart (`POST /api/v1/pricing/quote`), inspect `trace.applied` / `trace.rejected` and unit allocations, then retrieve (`GET /api/v1/pricing/quotes/{quote_id}`) or replay deterministically (`GET /api/v1/pricing/quotes/{quote_id}/replay`).
4. For `once_per_30_days` offers, verify eligibility (`GET /api/v1/redemptions/eligibility`), acquire a TTL hold (`POST /api/v1/redemptions/reserve` -> `RESERVED`), and finalize (`POST /api/v1/redemptions/{id}/confirm`) or relinquish (`POST /api/v1/redemptions/{id}/release`).

---

## 5. Automated Tests & Reproducibility Benchmarks

### Backend Tests (PostgreSQL 16)

```bash
# Ensure PostgreSQL 16 is up and migrated
POSTGRES_PORT=55432 docker compose up -d --wait postgres
POSTGRES_PORT=55432 docker compose up --exit-code-from migrate migrate

cd backend
python -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

export DATABASE_URL="postgresql+psycopg2://promoforge:promoforge_dev_password@127.0.0.1:55432/promoforge"
pytest tests -v --tb=short
```

### Frontend Tests & Production Build

```bash
cd frontend
npm install
npm test
npm run build
```

### Verification Harness & Benchmarks (from Repository Root)
See [harness/README.md](harness/README.md) for full options and environment variables:

```bash
# In-process 1,000-run determinism & 500-rule engine benchmark
backend/.venv/bin/python harness/invariants/determinism_1000.py
backend/.venv/bin/python harness/benchmarks/phase3_benchmark.py

# Live Docker Compose mid-load V1->V2 + 200-quote replay, HTTP load test & stage profiling
backend/.venv/bin/python harness/concurrency/version_replay_200.py
backend/.venv/bin/python harness/benchmarks/http_200rps_load.py --rps 200 --duration 10
backend/.venv/bin/python harness/benchmarks/profile_stage_breakdown.py
```

---

## 6. Performance Results and Known Limitations

Controlled HTTP measurements were executed against the single-worker Docker Compose stack using a `30`-line cart and `500` active rules (`harness/benchmarks/http_200rps_load.py`, `harness/benchmarks/profile_stage_breakdown.py`):

| Measurement | Result |
|---|---:|
| Pure pricing engine p95 | 37.39 ms |
| HTTP serial quote p95 | 99.18 ms |
| HTTP sustained paced test throughput | 16.9 RPS |
| HTTP sustained paced test p95 | 7,658.89 ms |
| HTTP sustained paced test errors | 0 / 2,000 |

- **200 RPS Target Not Demonstrated:** Although the pure optimization engine stays below `50 ms` (`37.39 ms` p95 on `N=60` in Phase 8; `45.09 ms` p95 on `N=90` sparse carts in Phase 7; `55.61 ms` p95 on bounded dense stress carts), the `200 RPS` scheduled HTTP workload achieved **`16.9 RPS`** (`0 / 2,000` errors) and **`7,658.89 ms` p95**. Therefore, **the requirement of `p95 < 50 ms` at `200 RPS` has NOT been demonstrated over HTTP**.
- **Measured Bottleneck Breakdown (`N=30` sequential calls):**
  - Snapshot lookup (`RuleSetSnapshotCache`): approximately **`0.011 ms`** mean.
  - Pure pricing engine (`optimize_pricing`): approximately **`25.04 ms`** mean (`33.53 ms` p95).
  - **Synchronous quote persistence and commit (`QuoteRepository.save_quote` + `COMMIT`):** approximately **`58 ms`** (`58.00 ms` mean, `66.35 ms` p95) on the request hot path, paired with a single Uvicorn worker (`--workers 1`) and default SQLAlchemy connection pool.
- **Additional Known Limitations:**
  - **No Global Listing Feeds:** Persisted quotes and redemptions are retrieved by ID (plus per-customer eligibility checks) rather than global list endpoints.
  - **Cross-Replica Cache Lag:** Multi-replica deployments without Redis rely on `RULE_CACHE_REFRESH_INTERVAL_SECONDS` (`2.0 s` default) for background snapshot convergence.
  - **Level 3 Rule Simulation Omitted:** Historical "what-if" replay against unpublished drafts was deliberately left out of scope.

*(Note: Options such as increasing Uvicorn worker count or tuning `synchronous_commit` / async quote persistence are recommended proposals below, not implemented features.)*

---

## 7. What I Would Do Next With Another Week

1. **Optimize synchronous quote persistence path:** Benchmark async `asyncpg` drivers, tuned batch/`synchronous_commit` trade-offs, or durable write-behind queues to eliminate the `~58 ms` synchronous DB commit stall from critical quote latency.
2. **Validate multi-worker HTTP throughput:** Run multi-worker ASGI (`uvicorn --workers 4+` with enlarged DB connection pools) in Docker Compose and re-measure cross-worker cache invalidation via PostgreSQL `LISTEN/NOTIFY`.
3. **Eliminate engine hot-path allocations:** Follow `cProfile` evidence (`44,340` Pydantic validator calls and double baseline materialization per `60` calls) by using lightweight internal structs before final boundary serialization.
4. **Re-run sustained `200 RPS` HTTP verification:** Execute automated `200 RPS` HTTP load + Nginx proxy saturation tests after persistence and worker changes to verify `< 50 ms` p95 end-to-end.
5. **Add operational observability & chaos tests:** Expose structured Prometheus latency histograms per stage, automate `kill -9` container restart chaos inside CI, and implement Level 3 draft simulation (`what-if`).

---

### Development History and Commit Evidence

PromoForge was developed incrementally across pure-domain, financial, optimization-engine, PostgreSQL persistence, FastAPI, React frontend, verification harness, and documentation phases, with full commit history preserved in the public GitHub repository:

- **Repository:** [https://github.com/tharun33vit/PromoForge](https://github.com/tharun33vit/PromoForge)
- **Commit History:** [https://github.com/tharun33vit/PromoForge/commits/master/](https://github.com/tharun33vit/PromoForge/commits/master/)
- **Branch:** `master`

The Git commit history provides direct evidence of incremental development across phases (with the GitHub commit log as the authoritative record):

| Commit | Date | Summary |
|---|---|---|
| `6a883e5` | 2026-12-09 | docs: finalize Aptos P3 design and documentation |
| `18b1b07` | 2026-12-09 | test(harness): add Phase 8 compliance verification scripts |
| `8cabb13` | 2026-12-09 | feat(frontend): complete PromoForge frontend |
| `dc61171` | 2026-12-08 | feat(api): complete Phase 5C application API and lifecycle |
| `2a6e391` | 2026-12-08 | feat(services): add immutable rule snapshots, cache, and pricing services |
| `6fbb401` | 2026-12-08 | feat(api): add Phase 5A schemas and error handling |
| `6343678` | 2026-12-08 | fix(engine): preserve search phase ordering in greedy incumbent |
| `eab80ed` | 2026-12-08 | feat(db): complete Phase 4A PostgreSQL foundation, migrations, and concurrency |
| `7e0acb4` | 2026-12-08 | perf(engine): add guarded exclusivity-conditioned component decomposition |
| `fd349d2` | 2026-12-08 | feat(engine): complete Phase 3 Branch-and-Bound optimizer and performance audit |
| `336633c` | 2026-12-08 | feat(engine): complete Phase 2 promotion evaluation |
