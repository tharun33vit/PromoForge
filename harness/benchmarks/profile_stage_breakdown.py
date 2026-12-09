"""Stage latency breakdown & cProfile hotspot verification (500 active rules, 30-line cart).

Separates:
  - Serial HTTP c=1 latency (:8000 direct & optional proxy URL)
  - Snapshot cache lookup time
  - Pure CPU optimize_pricing() execution time
  - PostgreSQL QuoteRepository.save_quote() + COMMIT time
  - Pydantic JSON response serialization time
  - cProfile top internal-time hotspots

Requires a running PromoForge API + PostgreSQL 16 database (via DATABASE_URL env var).

Run from repository root:
    backend\\.venv\\Scripts\\python.exe harness\\benchmarks\\profile_stage_breakdown.py
"""

from __future__ import annotations

import argparse
import cProfile
from datetime import datetime, timezone
import io
import os
from pathlib import Path
import pstats
import statistics
import sys
import time
import uuid
import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.api.schemas.quotes import PricingQuoteResponse  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.db.repositories import PersistedOptimizerConfig, QuoteRepository  # noqa: E402
from app.domain.cart import CustomerContext  # noqa: E402
from app.engine.optimizer import optimize_pricing  # noqa: E402
from app.services import RuleSetSnapshotCache  # noqa: E402
from harness.benchmarks.http_200rps_load import build_carts, build_sparse_rules_json  # noqa: E402
from harness.benchmarks.phase3_benchmark import _get_sparse_catalog, _percentile  # noqa: E402

DEFAULT_API_BASE_URL = os.environ.get("PROMOFORGE_API_BASE_URL", "http://127.0.0.1:8000/api/v1")
DEFAULT_PROXY_BASE_URL = os.environ.get("PROMOFORGE_PROXY_BASE_URL", "http://127.0.0.1:5173/api/v1")


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure HTTP c=1 latency, stage breakdown, and cProfile hotspots.")
    parser.add_argument("--base-url", default=DEFAULT_API_BASE_URL)
    parser.add_argument("--proxy-url", default=DEFAULT_PROXY_BASE_URL)
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL") or settings.database_url)
    args = parser.parse_args()

    base_api = args.base_url.rstrip("/")
    proxy_api = args.proxy_url.rstrip("/") if args.proxy_url else ""

    skus, cats, idx = _get_sparse_catalog()
    carts = build_carts(skus, cats, count=20)
    cart_payloads = [p for _, p in carts]
    domain_carts = [c for c, _ in carts]

    client = httpx.Client(trust_env=False, timeout=20.0)
    rules = build_sparse_rules_json()
    code = f"p8-prof-{uuid.uuid4().hex[:8]}"
    r = client.post(
        f"{base_api}/rule-sets",
        json={"code": code, "name": "Stage Breakdown Profile", "currency": "USD", "draft_rules": rules},
    )
    assert r.status_code == 201, r.text
    r_pub = client.post(f"{base_api}/rule-sets/{code}/publish", json={"published_by": "harness-prof"})
    assert r_pub.status_code == 200, r_pub.text

    for i in range(5):
        client.post(
            f"{base_api}/pricing/quote",
            json={"rule_set_code": code, "cart": cart_payloads[i], "customer": {"customer_id": f"pw-{i}"}},
        )

    h_lat = []
    for _ in range(30):
        t0 = time.perf_counter()
        rh = client.get(f"{base_api}/health")
        assert rh.status_code == 200
        h_lat.append((time.perf_counter() - t0) * 1000.0)

    q_c1_lat = []
    for i in range(40):
        t0 = time.perf_counter()
        rq = client.post(
            f"{base_api}/pricing/quote",
            json={"rule_set_code": code, "cart": cart_payloads[i % 20], "customer": {"customer_id": f"pc1-{i}"}},
        )
        assert rq.status_code == 200
        q_c1_lat.append((time.perf_counter() - t0) * 1000.0)

    nx_lat = []
    if proxy_api:
        for i in range(20):
            t0 = time.perf_counter()
            rq = client.post(
                f"{proxy_api}/pricing/quote",
                json={"rule_set_code": code, "cart": cart_payloads[i % 20], "customer": {"customer_id": f"pnx-{i}"}},
            )
            assert rq.status_code == 200
            nx_lat.append((time.perf_counter() - t0) * 1000.0)
    client.close()

    h_s = sorted(h_lat)
    q_s = sorted(q_c1_lat)
    print(f"HTTP_C1_HEALTH (N=30): p50={_percentile(h_s,50):.2f}ms p95={_percentile(h_s,95):.2f}ms")
    print(f"HTTP_C1_QUOTE_DIRECT (N=40): p50={_percentile(q_s,50):.2f}ms p95={_percentile(q_s,95):.2f}ms mean={statistics.fmean(q_s):.2f}ms")
    if nx_lat:
        nx_s = sorted(nx_lat)
        print(f"HTTP_C1_QUOTE_PROXY (N=20): p50={_percentile(nx_s,50):.2f}ms p95={_percentile(nx_s,95):.2f}ms mean={statistics.fmean(nx_s):.2f}ms")

    engine = create_engine(args.database_url, pool_pre_ping=True)
    sf = sessionmaker(autocommit=False, autoflush=False, expire_on_commit=False, bind=engine)
    cache = RuleSetSnapshotCache(sf, refresh_interval_seconds=60.0)
    entry = cache.get_by_code(code)
    q_repo = QuoteRepository()
    cfg = PersistedOptimizerConfig(max_nodes=10000, max_time_ms=None, enable_decomposition=True)

    t_cache, t_eng, t_db, t_ser = [], [], [], []
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    for i in range(30):
        cart = domain_carts[i % 20]
        ctx = CustomerContext(customer_id=f"sb-{i}", monthly_visit_count=1)
        t0 = time.perf_counter()
        entry = cache.get_by_code(code)
        t1 = time.perf_counter()
        opt = optimize_pricing(cart, entry.compiled_index, ctx, now)
        t2 = time.perf_counter()
        with sf() as s:
            row = q_repo.save_quote(
                s,
                rule_set_id=entry.rule_set_id,
                rule_set_version_id=entry.version_id,
                cart=cart,
                customer=ctx,
                evaluated_at=now,
                optimizer_result=opt,
                config=cfg,
            )
            s.commit()
        t3 = time.perf_counter()
        _ = PricingQuoteResponse.from_domain_and_model(
            quote_row=row,
            rule_set_code=code,
            quote=opt.quote,
        ).model_dump_json()
        t4 = time.perf_counter()

        t_cache.append((t1 - t0) * 1000.0)
        t_eng.append((t2 - t1) * 1000.0)
        t_db.append((t3 - t2) * 1000.0)
        t_ser.append((t4 - t3) * 1000.0)

    print(
        f"STAGE_MEAN_MS (N=30): cache={statistics.fmean(t_cache):.3f}ms | "
        f"engine={statistics.fmean(t_eng):.2f}ms (p95={_percentile(sorted(t_eng),95):.2f}ms) | "
        f"db_persist={statistics.fmean(t_db):.2f}ms (p95={_percentile(sorted(t_db),95):.2f}ms) | "
        f"json_ser={statistics.fmean(t_ser):.2f}ms"
    )
    engine.dispose()

    prof = cProfile.Profile()
    ctx = CustomerContext(customer_id="cprof", monthly_visit_count=1)
    prof.enable()
    for _ in range(3):
        for cart in domain_carts:
            optimize_pricing(cart, idx, ctx, now)
    prof.disable()
    buf = io.StringIO()
    pstats.Stats(prof, stream=buf).sort_stats("tottime").print_stats(15)
    print("=== CPROFILE TOP 15 BY TOTTIME (60 sparse 30L/500R calls) ===")
    print(buf.getvalue())


if __name__ == "__main__":
    main()
