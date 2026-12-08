"""Reproducible Phase 2 benchmark: 500 active rules on 30-line carts.

Strictly isolated in harness/ and measures actual timings without fabrication.
Run from repo root:
    backend\\.venv\\Scripts\\python.exe harness\\benchmarks\\phase2_benchmark.py
"""

from __future__ import annotations

import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Allow running directly without modifying backend/app/
REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.domain.cart import Cart, CartItem, CustomerContext  # noqa: E402
from app.domain.promotions import RuleSetSnapshot, parse_rule_set_snapshot  # noqa: E402
from app.engine.candidate_generator import generate_candidates  # noqa: E402
from app.engine.evaluator import evaluate_baseline  # noqa: E402
from app.engine.rule_index import CompiledRuleIndex  # noqa: E402


def build_500_rule_snapshot(seed: int = 42) -> RuleSetSnapshot:
    """Generate a deterministic 500-rule snapshot across all 6 Aptos P3 types."""
    rng = random.Random(seed)
    skus = [f"sku-{i:03d}" for i in range(120)]
    categories = [f"cat-{i:02d}" for i in range(20)]
    rules: list[dict] = []

    for i in range(500):
        priority = rng.randint(1, 50)
        excl = rng.choice([None, None, None, "G-PCT", "G-ORD", "G-BUNDLE"])
        stackable = rng.random() < 0.15

        if i < 200:
            scope = "item" if i % 2 == 0 else "category"
            pool = skus if scope == "item" else categories
            rules.append(
                {
                    "rule_id": f"PCT-{i:03d}",
                    "name": f"Pct {i}",
                    "rule_type": "percentage",
                    "target_scope": scope,
                    "targets": [rng.choice(pool)],
                    "percent_bps": rng.choice([500, 1000, 1500, 2000, 3000]),
                    "priority": priority,
                    "exclusivity_group": excl,
                    "stackable": stackable,
                }
            )
        elif i < 340:
            scope = "item" if i % 2 == 0 else "category"
            pool = skus if scope == "item" else categories
            rules.append(
                {
                    "rule_id": f"FIX-{i:03d}",
                    "name": f"Fix {i}",
                    "rule_type": "fixed",
                    "target_scope": scope,
                    "targets": [rng.choice(pool)],
                    "amount_minor": rng.choice([100, 250, 500, 800]),
                    "priority": priority,
                    "exclusivity_group": excl,
                    "stackable": stackable,
                }
            )
        elif i < 410:
            rules.append(
                {
                    "rule_id": f"BXGY-{i:03d}",
                    "name": f"BXGY {i}",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": [rng.choice(skus)],
                    "buy_quantity": rng.choice([1, 2]),
                    "get_scope": "item",
                    "get_targets": [rng.choice(skus)],
                    "get_quantity": 1,
                    "priority": priority,
                    "exclusivity_group": excl,
                    "stackable": False,
                }
            )
        elif i < 470:
            s1, s2 = rng.sample(skus, 2)
            rules.append(
                {
                    "rule_id": f"BND-{i:03d}",
                    "name": f"Bundle {i}",
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "item", "target": s1, "quantity": 1},
                        {"target_scope": "item", "target": s2, "quantity": 1},
                    ],
                    "bundle_price_minor": rng.choice([1200, 1800, 2500]),
                    "priority": priority,
                    "exclusivity_group": excl,
                    "stackable": False,
                }
            )
        elif i < 490:
            rules.append(
                {
                    "rule_id": f"ORD-{i:03d}",
                    "name": f"Order {i}",
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": rng.choice([2000, 5000, 10_000]),
                    "reward": {"kind": "fixed", "amount_minor": 500},
                    "priority": priority,
                    "exclusivity_group": "G-ORD",
                    "stackable": True,
                }
            )
        else:
            rules.append(
                {
                    "rule_id": f"VST-{i:03d}",
                    "name": f"Visit {i}",
                    "rule_type": "nth_visit",
                    "nth_visit": rng.randint(1, 5),
                    "reward": {"kind": "percentage", "percent_bps": 1000},
                    "priority": priority,
                    "exclusivity_group": "G-ORD",
                    "stackable": True,
                }
            )

    return parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})


def build_30_line_cart(seed: int) -> Cart:
    """Generate a deterministic 30-line cart."""
    rng = random.Random(seed)
    skus = [f"sku-{i:03d}" for i in range(120)]
    categories = [f"cat-{i:02d}" for i in range(20)]
    chosen_skus = rng.sample(skus, 30)
    items = tuple(
        CartItem(
            line_id=f"L{idx + 1}",
            sku=sku,
            category=categories[int(sku.split("-")[1]) % len(categories)],
            quantity=rng.randint(1, 3),
            unit_price_minor=rng.randint(500, 4000),
        )
        for idx, sku in enumerate(chosen_skus)
    )
    return Cart(currency="USD", items=items)


def percentile(sorted_values: list[float], pct: float) -> float:
    """Compute exact nearest-rank percentile."""
    idx = min(len(sorted_values) - 1, max(0, int((pct / 100.0) * len(sorted_values) + 0.999999) - 1))
    return sorted_values[idx]


def summarize(label: str, samples_ms: list[float]) -> None:
    s = sorted(samples_ms)
    mean = sum(s) / len(s)
    print(
        f"{label:<32} | n={len(s):>3} | "
        f"p50={percentile(s, 50):6.3f} ms | "
        f"p95={percentile(s, 95):6.3f} ms | "
        f"p99={percentile(s, 99):6.3f} ms | "
        f"max={s[-1]:6.3f} ms | mean={mean:6.3f} ms"
    )


def main() -> None:
    snapshot = build_500_rule_snapshot()
    carts = [build_30_line_cart(1000 + i) for i in range(200)]
    customer = CustomerContext(customer_id="bench-cust", monthly_visit_count=2)
    now = datetime(2026, 8, 10, tzinfo=timezone.utc)

    # 1. Measure Rule-Index Compilation (20 iterations)
    compile_ms: list[float] = []
    index = None
    for _ in range(20):
        t0 = time.perf_counter()
        index = CompiledRuleIndex.from_snapshot(snapshot)
        compile_ms.append((time.perf_counter() - t0) * 1000.0)
    assert index is not None

    # 2. Measure Candidate Retrieval (200 carts)
    retrieve_ms: list[float] = []
    relevant_counts: list[int] = []
    for cart in carts:
        t0 = time.perf_counter()
        rel = index.retrieve_relevant_rule_orders(cart)
        retrieve_ms.append((time.perf_counter() - t0) * 1000.0)
        relevant_counts.append(len(rel))

    # 3. Measure Candidate Generation (200 carts)
    candgen_ms: list[float] = []
    cand_counts: list[int] = []
    incomplete_count = 0
    for cart in carts:
        t0 = time.perf_counter()
        gen = generate_candidates(cart, index, customer, now)
        candgen_ms.append((time.perf_counter() - t0) * 1000.0)
        cand_counts.append(gen.total_candidates_generated)
        if not gen.is_search_space_complete:
            incomplete_count += 1

    # 4. Measure End-to-End Baseline Evaluation (200 carts)
    e2e_ms: list[float] = []
    for cart in carts:
        t0 = time.perf_counter()
        _ = evaluate_baseline(cart, index, customer, now)
        e2e_ms.append((time.perf_counter() - t0) * 1000.0)

    print("=== PromoForge Phase 2 Benchmark (500 active rules, 30-line carts) ===")
    summarize("Rule-index compilation", compile_ms)
    summarize("Candidate retrieval", retrieve_ms)
    summarize("Candidate generation", candgen_ms)
    summarize("End-to-end baseline eval", e2e_ms)
    print(
        f"Relevant rules/cart: min={min(relevant_counts)}, "
        f"avg={sum(relevant_counts)/len(relevant_counts):.1f}, max={max(relevant_counts)}"
    )
    print(
        f"Candidates/cart:     min={min(cand_counts)}, "
        f"avg={sum(cand_counts)/len(cand_counts):.1f}, max={max(cand_counts)}, "
        f"incomplete={incomplete_count}/{len(carts)}"
    )


if __name__ == "__main__":
    main()
