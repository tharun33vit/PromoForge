# PromoForge Verification Harness

This directory is strictly separated from production application code (`backend/app/`). Every script resolves paths relative to the repository root and uses environment variables rather than hardcoded credentials or host-specific paths.

## Directory Layout

- `golden_carts/pack_40.py` — Deterministic 40-cart golden pack (`G01`–`G40`, including adversarial greedy-failure cases) consumed by `backend/tests/unit/test_golden_40.py`.
- `reference_solver/brute_force.py` — Independent $2^{|C|}$ exhaustive solver (`|C| <= 14`) sharing zero engine compatibility or evaluation code, compared against `optimize_pricing()` via Hypothesis in `backend/tests/property/test_optimizer_vs_bruteforce.py`.
- `invariants/determinism_1000.py` — Pure in-process 1,000-run determinism check verifying identical totals, tie-breaks, applied/rejected traces, and largest-remainder unit allocations.
- `concurrency/worker_redemptions.py` — Two-process concurrent redemption worker invoked by `backend/tests/integration/test_redemptions_lifecycle_and_concurrency.py` (`200` concurrent claims across 2 spawned OS processes).
- `concurrency/version_replay_200.py` — Live HTTP mid-load `V1 -> V2` publication cutover (`0` mixed-version quotes) and `200`-quote historical `GET /api/v1/pricing/quotes/{id}/replay` verifier.
- `benchmarks/phase2_benchmark.py` — Phase 2 indexed candidate generation & baseline evaluation profiler (`500` active rules, `30`-line cart).
- `benchmarks/phase3_benchmark.py` — Multi-stage Phase 3 Branch-and-Bound & decomposed solver benchmark across sparse, 25 ms bounded stress, dense, BXGY, bundle, greedy-trap, and budget-exhaustion workloads.
- `benchmarks/http_200rps_load.py` — Reproducible HTTP paced `200 RPS` load script (`10 s`, `2,000` requests) against live Docker Compose using `500` active rules and `30`-line carts, plus pure engine baseline comparison.
- `benchmarks/profile_stage_breakdown.py` — Measures serial `c=1` HTTP latency, separates snapshot cache lookup vs CPU engine vs synchronous PostgreSQL quote commit vs Pydantic JSON serialization, and prints top `cProfile` hotspots.

## Prerequisites & Execution Commands

Run from repository root using the backend virtual environment (`backend/.venv` or active Python environment with `backend` dependencies installed).

### Pure In-Process Checks (No Docker/PostgreSQL Required)

```bash
# 1,000-run tie-break & unit allocation determinism
python harness/invariants/determinism_1000.py

# Multi-workload Phase 3 engine benchmark
python harness/benchmarks/phase3_benchmark.py
```

### Live Stack Checks (Docker Compose Running on Port 8000 & Migrated PG16)

Optional environment variables:
- `PROMOFORGE_API_BASE_URL` (default: `http://127.0.0.1:8000/api/v1`)
- `PROMOFORGE_PROXY_BASE_URL` (default: `http://127.0.0.1:5173/api/v1`)
- `DATABASE_URL` (defaults to `settings.database_url`, e.g. `postgresql+psycopg2://promoforge:promoforge_dev_password@127.0.0.1:55432/promoforge`)

```bash
# Mid-load V1->V2 publish & 200 historical quote replays
python harness/concurrency/version_replay_200.py

# HTTP 200 RPS paced load test (30-line cart, 500 active rules)
python harness/benchmarks/http_200rps_load.py --rps 200 --duration 10

# Stage breakdown & cProfile bottleneck profiler
python harness/benchmarks/profile_stage_breakdown.py

# Two-process 200-worker redemption concurrency & financial Hypothesis checks (pytest)
pytest backend/tests/integration/test_redemptions_lifecycle_and_concurrency.py -v
pytest backend/tests/property/test_financial_properties.py -v --hypothesis-show-statistics
```
