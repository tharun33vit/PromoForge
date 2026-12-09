"""Reproducible HTTP load benchmark: 30-line cart + 500 active rules against live API.

Requires a running PromoForge API + PostgreSQL 16 backend (e.g. Docker Compose).

Run from repository root:
    backend\\.venv\\Scripts\\python.exe harness\\benchmarks\\http_200rps_load.py
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import os
from pathlib import Path
import platform
import random
import statistics
import sys
import time
import uuid
import httpx

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT))

from app.domain.cart import Cart, CartItem, CustomerContext  # noqa: E402
from app.engine.optimizer import optimize_pricing  # noqa: E402
from harness.benchmarks.phase3_benchmark import _get_sparse_catalog, _percentile  # noqa: E402

DEFAULT_API_BASE_URL = os.environ.get("PROMOFORGE_API_BASE_URL", "http://127.0.0.1:8000/api/v1")
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)


def build_sparse_rules_json() -> list[dict]:
    """Generate the deterministic 500-rule sparse promotion set in API JSON format."""
    rng = random.Random(42)
    skus = tuple(f"sku-{i:04d}" for i in range(1500))
    cats = tuple(f"cat-{i:03d}" for i in range(80))
    rules: list[dict] = []
    for i in range(500):
        prio = rng.randint(1, 50)
        excl = rng.choice([None, None, None, "G-PCT", "G-ORD"])
        stackable = rng.random() < 0.15
        if i < 220:
            scope = "item" if i % 2 == 0 else "category"
            pool = skus if scope == "item" else cats
            rules.append({
                "rule_id": f"SP-PCT-{i:03d}",
                "name": f"Pct {i}",
                "rule_type": "percentage",
                "target_scope": scope,
                "targets": [rng.choice(pool)],
                "percent_bps": rng.choice([500, 1000, 1500, 2000]),
                "priority": prio,
                "exclusivity_group": excl,
                "stackable": stackable,
            })
        elif i < 380:
            scope = "item" if i % 2 == 0 else "category"
            pool = skus if scope == "item" else cats
            rules.append({
                "rule_id": f"SP-FIX-{i:03d}",
                "name": f"Fix {i}",
                "rule_type": "fixed",
                "target_scope": scope,
                "targets": [rng.choice(pool)],
                "amount_minor": rng.choice([100, 250, 500]),
                "priority": prio,
                "exclusivity_group": excl,
                "stackable": stackable,
            })
        elif i < 470:
            s1, s2 = rng.sample(skus, 2)
            rules.append({
                "rule_id": f"SP-BND-{i:03d}",
                "name": f"Bnd {i}",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": s1, "quantity": 1},
                    {"target_scope": "item", "target": s2, "quantity": 1},
                ],
                "bundle_price_minor": 1800,
                "priority": prio,
                "exclusivity_group": excl,
                "stackable": False,
            })
        else:
            rules.append({
                "rule_id": f"SP-ORD-{i:03d}",
                "name": f"Ord {i}",
                "rule_type": "order_spend_threshold",
                "threshold_minor": rng.choice([5000, 10000]),
                "reward": {"kind": "fixed", "amount_minor": 500},
                "priority": prio,
                "exclusivity_group": "G-ORD",
                "stackable": True,
            })
    return rules


def build_carts(skus: tuple[str, ...], cats: tuple[str, ...], count: int = 20) -> list[tuple[Cart, dict]]:
    """Build deterministic 30-line carts paired with JSON request payloads."""
    out: list[tuple[Cart, dict]] = []
    for k in range(count):
        rng = random.Random(1000 + k)
        picked_skus = rng.sample(skus, 30)
        items_domain = tuple(
            CartItem(
                line_id=f"L{idx + 1}",
                sku=sku,
                category=rng.choice(cats),
                quantity=1 if idx % 3 else 2,
                unit_price_minor=1000 + (idx % 5) * 250,
            )
            for idx, sku in enumerate(picked_skus)
        )
        cart = Cart(currency="USD", items=items_domain)
        items_json = [
            {
                "line_id": it.line_id,
                "sku": it.sku,
                "category": it.category,
                "quantity": it.quantity,
                "unit_price_minor": it.unit_price_minor,
            }
            for it in items_domain
        ]
        out.append((cart, {"currency": "USD", "items": items_json}))
    return out


def summarize(label: str, latencies_ms: list[float], errors: int, total_wall_s: float, total_reqs: int) -> None:
    s = sorted(latencies_ms)
    achieved_rps = len(latencies_ms) / total_wall_s if total_wall_s > 0 else 0.0
    err_rate = (errors / total_reqs * 100.0) if total_reqs > 0 else 0.0
    if s:
        print(
            f"{label}: total={total_reqs} ok={len(s)} err={errors} ({err_rate:.2f}%) "
            f"wall={total_wall_s:.2f}s rps={achieved_rps:.1f} | "
            f"p50={_percentile(s, 50):.2f}ms p95={_percentile(s, 95):.2f}ms "
            f"p99={_percentile(s, 99):.2f}ms max={s[-1]:.2f}ms mean={statistics.fmean(s):.2f}ms"
        )
    else:
        print(f"{label}: total={total_reqs} ok=0 err={errors} (100.00%) wall={total_wall_s:.2f}s")


async def run_http_benchmarks(
    base_api: str,
    code: str,
    cart_payloads: list[dict],
    *,
    warmup_reqs: int,
    target_rps: int,
    duration_s: float,
    health_duration_s: float,
) -> None:
    limits = httpx.Limits(max_connections=128, max_keepalive_connections=128)
    async with httpx.AsyncClient(trust_env=False, timeout=30.0, limits=limits) as client:
        # 1. Warmup
        sem = asyncio.Semaphore(10)
        warm_lat: list[float] = []
        warm_err = 0

        async def _warm_one(i: int) -> None:
            nonlocal warm_err
            async with sem:
                payload = {
                    "rule_set_code": code,
                    "cart": cart_payloads[i % len(cart_payloads)],
                    "customer": {"customer_id": f"warm-{i}", "monthly_visit_count": 1},
                }
                t0 = time.perf_counter()
                try:
                    r = await client.post(f"{base_api}/pricing/quote", json=payload)
                    dt = (time.perf_counter() - t0) * 1000.0
                    if r.status_code == 200:
                        warm_lat.append(dt)
                    else:
                        warm_err += 1
                except Exception:
                    warm_err += 1

        tw0 = time.perf_counter()
        await asyncio.gather(*[_warm_one(i) for i in range(warmup_reqs)])
        summarize(f"HTTP_WARMUP_{warmup_reqs}", warm_lat, warm_err, time.perf_counter() - tw0, warmup_reqs)

        # 2. Paced target RPS test
        total_reqs = int(target_rps * duration_s)
        sem_load = asyncio.Semaphore(64)
        lat_load: list[float] = []
        err_load = 0
        err_samples: list[str] = []

        async def _send_scheduled(i: int, start_t: float) -> None:
            nonlocal err_load
            target_t = start_t + (i / target_rps)
            now_t = time.perf_counter()
            if target_t > now_t:
                await asyncio.sleep(target_t - now_t)
            async with sem_load:
                payload = {
                    "rule_set_code": code,
                    "cart": cart_payloads[i % len(cart_payloads)],
                    "customer": {"customer_id": f"load-{i}", "monthly_visit_count": 1},
                }
                t0 = time.perf_counter()
                try:
                    r = await client.post(f"{base_api}/pricing/quote", json=payload)
                    dt = (time.perf_counter() - t0) * 1000.0
                    if r.status_code == 200:
                        lat_load.append(dt)
                    else:
                        err_load += 1
                        if len(err_samples) < 5:
                            err_samples.append(f"HTTP {r.status_code}: {r.text[:120]}")
                except Exception as exc:
                    err_load += 1
                    if len(err_samples) < 5:
                        err_samples.append(repr(exc))

        t_load0 = time.perf_counter()
        await asyncio.gather(*[_send_scheduled(i, t_load0) for i in range(total_reqs)])
        wall_load = time.perf_counter() - t_load0
        summarize(f"HTTP_PACED_{target_rps}RPS_{duration_s:g}S", lat_load, err_load, wall_load, total_reqs)
        if err_samples:
            print("HTTP_LOAD_ERR_SAMPLES:", err_samples)

        # 3. Lightweight GET /health check at target_rps
        if health_duration_s > 0:
            health_reqs = int(target_rps * health_duration_s)
            lat_hlth: list[float] = []
            err_hlth = 0

            async def _send_health(i: int, start_t: float) -> None:
                nonlocal err_hlth
                target_t = start_t + (i / target_rps)
                now_t = time.perf_counter()
                if target_t > now_t:
                    await asyncio.sleep(target_t - now_t)
                t0 = time.perf_counter()
                try:
                    r = await client.get(f"{base_api}/health")
                    dt = (time.perf_counter() - t0) * 1000.0
                    if r.status_code == 200:
                        lat_hlth.append(dt)
                    else:
                        err_hlth += 1
                except Exception:
                    err_hlth += 1

            th0 = time.perf_counter()
            await asyncio.gather(*[_send_health(i, th0) for i in range(health_reqs)])
            summarize(
                f"HTTP_HEALTH_{target_rps}RPS_{health_duration_s:g}S",
                lat_hlth,
                err_hlth,
                time.perf_counter() - th0,
                health_reqs,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="HTTP paced load test for PromoForge (30L cart, 500 rules).")
    parser.add_argument("--base-url", default=DEFAULT_API_BASE_URL)
    parser.add_argument("--warmup", type=int, default=100)
    parser.add_argument("--rps", type=int, default=200)
    parser.add_argument("--duration", type=float, default=10.0)
    parser.add_argument("--health-duration", type=float, default=5.0)
    args = parser.parse_args()
    base_api = args.base_url.rstrip("/")

    print("=== ENV ===")
    print(f"Python={platform.python_version()} OS={platform.platform()} CPU_COUNT={os.cpu_count()}")
    skus, cats, idx = _get_sparse_catalog()
    carts = build_carts(skus, cats, count=20)
    domain_carts = [c for c, _ in carts]
    cart_payloads = [p for _, p in carts]
    ctx = CustomerContext(customer_id="engine-bench", monthly_visit_count=1)

    engine_lat: list[float] = []
    for _ in range(3):
        for cart in domain_carts:
            t0 = time.perf_counter()
            optimize_pricing(cart, idx, ctx, NOW)
            engine_lat.append((time.perf_counter() - t0) * 1000.0)
    s_eng = sorted(engine_lat)
    print(
        f"ENGINE_ONLY_30L_500R (N={len(engine_lat)}): p50={_percentile(s_eng, 50):.2f}ms "
        f"p95={_percentile(s_eng, 95):.2f}ms p99={_percentile(s_eng, 99):.2f}ms "
        f"mean={statistics.fmean(s_eng):.2f}ms"
    )

    suffix = uuid.uuid4().hex[:8]
    code = f"p8-http500-{suffix}"
    c = httpx.Client(trust_env=False, timeout=30.0)
    rules = build_sparse_rules_json()
    assert len(rules) == 500
    r = c.post(
        f"{base_api}/rule-sets",
        json={"code": code, "name": f"HTTP 500-rule Bench {suffix}", "currency": "USD", "draft_rules": rules},
    )
    assert r.status_code == 201, r.text
    r_pub = c.post(f"{base_api}/rule-sets/{code}/publish", json={"published_by": "harness-bench"})
    assert r_pub.status_code == 200, r_pub.text
    c.close()
    print(f"PUBLISHED_500_RULE_SET={code} version={r_pub.json()['version_number']}")

    asyncio.run(
        run_http_benchmarks(
            base_api,
            code,
            cart_payloads,
            warmup_reqs=args.warmup,
            target_rps=args.rps,
            duration_s=args.duration,
            health_duration_s=args.health_duration,
        )
    )


if __name__ == "__main__":
    main()
