# PromoForge — Intelligent Promotion & Pricing Engine (Aptos P3)

> **Status:** Phases 0–5C Complete (Financial Foundation, Promotion Evaluation Engine, Exact Branch-and-Bound + Component Decomposition Optimizer, PostgreSQL 16 Persistence & Concurrency, API Schemas/Error Handling, Immutable Snapshot Cache & Application Services, and Thin FastAPI v1 Routes + Lifespan). Phase 6 (`200 req/s` end-to-end HTTP load testing & performance validation) remains.

## 1. Overview & Architecture

PromoForge is a deterministic promotion and pricing engine built for the **Aptos 2027 Intern Hiring Coding Assessment (Problem P3)**.

- **Architecture Style:** Modular monolith enforcing strict unidirectional boundaries:
  - **API Layer (`backend/app/api/`, `backend/app/main.py`):** Thin FastAPI routers, dependency injection, OpenAPI metadata, global sanitized error handling (`ErrorResponse` / `ErrorDetail`), and lifespan management. Zero pricing/DB business logic lives in routes.
  - **Application Services (`backend/app/services/`):** Orchestrates `RuleSetService`, `PricingService`, `QuoteService`, `RedemptionService`, and the thread-safe `RuleSetSnapshotCache`.
  - **Repositories & PostgreSQL (`backend/app/db/`):** SQLAlchemy 2.0 adapters for draft versioning, immutable snapshots, quote persistence/replay, 30-day promotion redemptions, and `SKIP LOCKED` expiration cleanup (`ReservationExpirationSweeper`).
  - **Pure Domain, Financial & Optimization Engine (`backend/app/domain/`, `backend/app/financial/`, `backend/app/engine/`):** Pure Python with zero FastAPI or SQLAlchemy imports. Uses exact integer minor-unit arithmetic (`BIGINT` / largest-remainder allocation) and exact Branch-and-Bound with guarded exclusivity-conditioned component decomposition.
  - **Verification Harness (`harness/`):** Data generators, 40-cart golden suite, independent `2^|C|` brute-force oracle, and concurrency/benchmark runners.
  - **Frontend (`frontend/`):** Minimal React 18 + TypeScript + Vite scaffold.

### Critical Pricing Request Flow

```
HTTP POST /api/v1/pricing/quote
  -> PricingService.price_cart()
  -> Pin ONE immutable CompiledRuleSetSnapshot from RuleSetSnapshotCache
  -> Validate cart currency & capture ONE UTC evaluated_at timestamp
  -> Short-lived DB read of customer 30-day active redemptions (if required by ruleset)
  -> Release/close DB session & return connection to pool BEFORE optimization
  -> Run pure optimize_pricing() (no SQL, no DB locks held)
  -> Short-lived DB write persisting immutable PricingQuoteModel
```

## 2. API Endpoint Reference (`/api/v1`)

Interactive API documentation is exposed at `/docs` (Swagger UI), `/redoc`, and `/openapi.json`.

### Health
- `GET /api/v1/health` — Returns liveness status (`"ok"`), service metadata, lightweight PostgreSQL `SELECT 1` status (`"ok"` or `"unavailable"`), sweeper status, and cached rule-set count (never exposes DB credentials or stack traces).
- `GET /api/v1/ready` — Strict readiness probe verifying PostgreSQL connectivity (`200` when reachable, sanitized `503` when unavailable; used by Docker Compose backend healthcheck).

### Rule-Set Management
- `POST /api/v1/rule-sets` — Create a draft rule-set workspace (`201`).
- `GET /api/v1/rule-sets` — List rule sets with pagination (`limit`, `offset`).
- `GET /api/v1/rule-sets/{rule_set_code}` — Retrieve draft revision and active version pointer.
- `PUT /api/v1/rule-sets/{rule_set_code}/draft` — Update draft using optimistic locking (`expected_revision`; returns `409 DRAFT_REVISION_CONFLICT` on stale revision).
- `POST /api/v1/rule-sets/{rule_set_code}/publish` — Atomically commit & activate draft (or specify `version_id`), verify SHA-256 checksum, update `rule_set_activations`, and refresh `RuleSetSnapshotCache`.
- `GET /api/v1/rule-sets/{rule_set_code}/versions` — List immutable published versions (`limit`, `offset`).
- `GET /api/v1/rule-sets/{rule_set_code}/versions/{version_number}` — Retrieve a specific historical immutable version after SHA-256 verification.

### Pricing & Quote Replay
- `POST /api/v1/pricing/quote` — Calculate exact optimal pricing using the pinned active snapshot and persist an immutable quote with line/unit allocation, applied/rejected trace, and optimizer metadata.
- `GET /api/v1/pricing/quotes/{quote_id}` — Retrieve a persisted quote, verifying historical ruleset version SHA-256 and total conservation (never substitutes a newer active ruleset).
- `GET /api/v1/pricing/quotes/{quote_id}/replay` — Deterministically verify/replay a persisted quote against its historical rule-set version (`REPLAY_EXACT_MATCH` or stored snapshot preservation under engine/build mismatch or `TIME_LIMIT`).

### Redemptions (Once-Per-30-Days)
- `POST /api/v1/redemptions/reserve` — Acquire a short-TTL `RESERVED` claim (`201`, forbids `order_id` and client-controlled timestamps; checks optional `quote_id` customer/version lineage).
- `POST /api/v1/redemptions/{redemption_id}/confirm` — Confirm a `RESERVED` claim before DB `expires_at` (`409 RESERVATION_EXPIRED` on expiry, `409 INVALID_RESERVATION_STATE` on concurrent state change).
- `POST /api/v1/redemptions/{redemption_id}/release` — Release an active `RESERVED` claim.
- `GET /api/v1/redemptions/eligibility` — Check active `RESERVED`/`CONFIRMED` 30-day claims for a `customer_id` and `rule_set_code`.
- `GET /api/v1/redemptions/{redemption_id}` — Retrieve redemption state and DB-authoritative timestamps.

## 3. Environment Configuration

Copy `.env.example` to `.env`:

```bash
cp .env.example .env
```

Key environment variables (`backend/app/core/config.py`):

| Variable | Default | Description |
| --- | --- | --- |
| `APP_NAME` | `PromoForge` | Service title in health and OpenAPI |
| `APP_ENV` | `development` | Runtime environment identifier |
| `API_V1_PREFIX` | `/api/v1` | Base path for v1 endpoints |
| `DATABASE_URL` | `postgresql+psycopg2://promoforge:promoforge_dev_password@localhost:5432/promoforge` | PostgreSQL SQLAlchemy URL |
| `OPTIMIZER_SEARCH_BUDGET` | `10000` | Default node budget (`ge=1`) |
| `OPTIMIZER_MAX_TIME_MS` | `None` | Optional finite positive wall-clock optimizer cap (ms) |
| `RULE_CACHE_REFRESH_INTERVAL_SECONDS` | `2.0` | In-process snapshot cache refresh interval (seconds) |
| `DEFAULT_REDEMPTION_TTL_SECONDS` | `900` | Default reservation hold TTL (`ge=1`) |
| `SWEEPER_ENABLED` | `true` | Enables background `ReservationExpirationSweeper` in lifespan |
| `SWEEPER_INTERVAL_SECONDS` | `60.0` | Interval between expiration sweep batches |
| `POSTGRES_PORT` | `5432` | Docker Compose host port mapping for PostgreSQL 16 |

## 4. Local Setup & Running Locally

### Backend

```bash
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1   # Linux/macOS: source .venv/bin/activate
python -m pip install -e ".[dev]"

# Apply PostgreSQL migrations first, then start API server:
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm test
npm run build
npm run dev
```

## 5. Docker Compose & Database Migrations

```bash
# Build and start PostgreSQL 16, run Alembic migrations, then start backend + frontend:
docker compose up --build -d

# Check migration revision cleanly inside container or local environment:
docker compose exec backend alembic current

# Tear down cleanly (preserves postgres_data volume unless -v is passed):
docker compose down
```

- `migrate` runs `alembic upgrade head` once after `postgres` is healthy (`20261208_0001`).
- `backend` waits for `postgres` healthy AND `migrate` completed successfully (`condition: service_completed_successfully`); FastAPI startup never runs Alembic automatically.

## 6. Testing & Verification Commands

```bash
# Start PostgreSQL 16 + apply migrations cleanly (use POSTGRES_PORT=55432 on Windows if local PG occupies 5432)
$env:POSTGRES_PORT="55432"; docker compose up -d postgres migrate
$env:DATABASE_URL="postgresql+psycopg2://promoforge:promoforge_dev_password@127.0.0.1:55432/promoforge"

# Full backend test suite (unit, property oracle, golden-40, DB concurrency, API & lifespan integration)
.\backend\.venv\Scripts\python.exe -m pytest -v --tb=short

# Phase 3 in-process optimizer benchmarks
.\backend\.venv\Scripts\python.exe harness\benchmarks\phase3_benchmark.py
```

## 7. Correctness, Concurrency & Cache Design Decisions

- **Immutable Compiled Snapshots & Read-Only Indexes:** `CompiledRuleSetSnapshot` detaches completely from ORM rows, verifies SHA-256 checksums (`canonical_rules_sha256`), validates rules via Pydantic v2 frozen models, and exposes read-only `MappingProxyType` SKU/category indexes (`CompiledRuleIndex`) cloned defensively in `__post_init__`.
- **Snapshot Cache Consistency Model:** `RuleSetSnapshotCache` uses copy-on-write atomic dictionary replacement (`_by_id`, `_code_to_id`) and monotonic invalidation sequences (`_invalidate_seq`, `_last_invalidated_seq`). Concurrent requests pin a single complete version for their full duration without mixing rules across versions; failed refreshes preserve the last valid snapshot; across multiple OS worker processes, eventual refresh is bounded by `RULE_CACHE_REFRESH_INTERVAL_SECONDS` (no Redis dependency).
- **Redemption Concurrency Guarantees:** `RedemptionRepository` serializes claims via transaction-scoped `pg_advisory_xact_lock`, evaluates TTLs and 30-day exclusivity against PostgreSQL `clock_timestamp()` (not frozen transaction `now()`), enforces single-binding `order_id` and trigger-controlled transition timestamps, backs exclusions with a PostgreSQL GiST `EXCLUDE USING gist` constraint (`excl_redemption_30d_window`), and isolates expiry-confirmation rollback recovery inside a fresh session with lock reacquisition and conditional `status = 'RESERVED'` updates.
- **Degraded Startup Policy:** During FastAPI lifespan startup, `snapshot_cache.refresh_all()` warms active snapshots asynchronously; if DB warm-up fails temporarily at boot, the API logs the failure without leaking credentials and remains alive so `/api/v1/health` reports liveness with `database: "unavailable"` (while `/api/v1/ready` returns `503`) and snapshots load on demand once DB recovers.

## 8. Known Limitations

- **Optimization Performance Budget:** Under the Phase 3 in-process benchmark (`harness/benchmarks/phase3_benchmark.py`), sparse 500-rule / 30-line workloads meet strict `< 50 ms` targets via guarded exclusivity-conditioned component decomposition, while dense/non-decomposable adversarial workloads may exhaust time/node budgets (`BUDGET_EXHAUSTED` / `INCOMPLETE_CANDIDATES`) rather than meeting universal `< 50 ms` optimality.
- **HTTP Load Verification (Phase 6):** End-to-end `200 req/s` HTTP load testing (`Locust`) is scheduled for Phase 6 and has not yet been executed against the new Phase 5C endpoints.

## 9. Internal Architecture Docs

- [Requirements Traceability](docs/REQUIREMENTS_TRACEABILITY.md)
- [Design Document](docs/DESIGN.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Architecture Decision Records](docs/DECISIONS.md)
