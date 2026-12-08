"""Reproducible multi-stage Phase 3 benchmark across 6 workload classes.

Measures separately:
  - candidate_generation_ms
  - baseline_incumbent_ms
  - bnb_search_ms
  - materialization_ms
  - json_serialization_ms
  - end_to_end_optimize_ms (uninstrumented optimize_pricing call)

Run from repo root:
    backend\\.venv\\Scripts\\python.exe harness\\benchmarks\\phase3_benchmark.py
"""

from __future__ import annotations

from functools import lru_cache
import platform
import random
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))
sys.path.insert(0, str(REPO_ROOT))

from app.domain.cart import Cart, CartItem, CustomerContext  # noqa: E402
from app.domain.pricing import OptimalityStatus  # noqa: E402
from app.domain.promotions import parse_rule_set_snapshot  # noqa: E402
from app.engine.candidate_generator import generate_candidates  # noqa: E402
from app.engine.decomposed_solver import try_solve_decomposed  # noqa: E402
from app.engine.evaluator import materialize_pricing_result  # noqa: E402
from app.engine.optimizer import (  # noqa: E402
    SearchBudget,
    _classify_unselected_rules,
    _replay_canonical_execution,
    _run_branch_and_bound,
    compute_greedy_incumbent,
    optimize_pricing,
)
from app.engine.rule_index import CompiledRuleIndex  # noqa: E402
from app.engine.search_state import build_search_plan, compute_score_key  # noqa: E402
from harness.benchmarks.phase2_benchmark import (  # noqa: E402
    build_30_line_cart,
    build_500_rule_snapshot,
)

NOW = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="bench-cust")


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = rank - lo
    return sorted_vals[lo] + frac * (sorted_vals[hi] - sorted_vals[lo])


def _stats(vals: list[float]) -> dict[str, float]:
    s = sorted(vals)
    return {
        "p50": _percentile(s, 50.0),
        "p95": _percentile(s, 95.0),
        "p99": _percentile(s, 99.0),
        "max": s[-1],
        "mean": statistics.fmean(s),
    }


@lru_cache(maxsize=2)
def _get_sparse_catalog() -> tuple[tuple[str, ...], tuple[str, ...], CompiledRuleIndex]:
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
                "components": [{"target_scope": "item", "target": s1, "quantity": 1}, {"target_scope": "item", "target": s2, "quantity": 1}],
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
    idx = CompiledRuleIndex.from_snapshot(parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules}))
    return skus, cats, idx


@lru_cache(maxsize=2)
def _get_stress_index() -> CompiledRuleIndex:
    return CompiledRuleIndex.from_snapshot(build_500_rule_snapshot(seed=42))


def _workload_sparse_500_30(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    """Realistic sparse retail workload: 500 rules across 1,500 SKUs and 80 categories."""
    skus, cats, idx = _get_sparse_catalog()
    c_rng = random.Random(seed)
    chosen_skus = c_rng.sample(skus, 30)
    items = tuple(
        CartItem(
            line_id=f"L{k + 1}",
            sku=s,
            category=cats[int(s.split("-")[1]) % len(cats)],
            quantity=c_rng.randint(1, 2),
            unit_price_minor=c_rng.randint(800, 3500),
        )
        for k, s in enumerate(chosen_skus)
    )
    return Cart(currency="USD", items=items), idx, SearchBudget(max_nodes=10_000)


def _workload_stress_500_30_anytime(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    """Dense 500-rule stress workload (Phase 2 catalog) bounded by 25ms anytime budget."""
    idx = _get_stress_index()
    cart = build_30_line_cart(seed=seed)
    return cart, idx, SearchBudget(max_nodes=10_000, max_time_ms=25.0)


def _workload_dense_conflicting(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    rng = random.Random(seed)
    skus = ["s1", "s2", "s3", "s4", "s5", "s6"]
    items = tuple(
        CartItem(
            line_id=f"L{i + 1}",
            sku=sku,
            category="c1" if i < 3 else "c2",
            quantity=rng.randint(1, 2),
            unit_price_minor=rng.randint(800, 2500),
        )
        for i, sku in enumerate(skus)
    )
    rules = [
        {"rule_id": "P1", "name": "P1", "rule_type": "percentage", "target_scope": "category", "targets": ["c1"], "percent_bps": 2500, "priority": 8},
        {"rule_id": "P2", "name": "P2", "rule_type": "percentage", "target_scope": "category", "targets": ["c2"], "percent_bps": 3000, "priority": 7},
        {"rule_id": "F1", "name": "F1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1", "s3"], "amount_minor": 400, "stackable": True, "priority": 6},
        {"rule_id": "B1", "name": "B1", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "s1", "quantity": 1}, {"target_scope": "item", "target": "s4", "quantity": 1}], "bundle_price_minor": 2000, "priority": 10},
        {"rule_id": "B2", "name": "B2", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "s2", "quantity": 1}, {"target_scope": "item", "target": "s5", "quantity": 1}], "bundle_price_minor": 1900, "priority": 9},
        {"rule_id": "BX1", "name": "BX1", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["s3"], "buy_quantity": 1, "get_scope": "item", "get_targets": ["s6"], "get_quantity": 1, "priority": 10},
        {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 5000, "reward": {"kind": "fixed", "amount_minor": 500}, "stackable": True, "priority": 4},
        {"rule_id": "O2", "name": "O2", "rule_type": "order_spend_threshold", "threshold_minor": 6000, "reward": {"kind": "percentage", "percent_bps": 1000}, "stackable": False, "priority": 3},
    ]
    return Cart(currency="USD", items=items), CompiledRuleIndex.from_snapshot(
        parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    ), SearchBudget(max_nodes=10_000)


def _workload_bxgy_heavy(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    rng = random.Random(seed)
    items = tuple(
        CartItem(
            line_id=f"L{i + 1}",
            sku=f"app-{i}",
            category="apparel",
            quantity=1,
            unit_price_minor=rng.choice([1000, 1500, 2000]),
        )
        for i in range(6)
    )
    rules = [
        {"rule_id": "BX-A", "name": "B1G1 apparel", "rule_type": "buy_x_get_y", "buy_scope": "category", "buy_targets": ["apparel"], "buy_quantity": 1, "get_scope": "category", "get_targets": ["apparel"], "get_quantity": 1, "priority": 10},
        {"rule_id": "ST-0", "name": "30% off app-0", "rule_type": "percentage", "target_scope": "item", "targets": ["app-0"], "percent_bps": 3000, "stackable": True, "priority": 8},
        {"rule_id": "ST-2", "name": "40% off app-2", "rule_type": "percentage", "target_scope": "item", "targets": ["app-2"], "percent_bps": 4000, "stackable": True, "priority": 7},
        {"rule_id": "NS-4", "name": "600 off app-4", "rule_type": "fixed", "target_scope": "item", "targets": ["app-4"], "amount_minor": 600, "stackable": False, "priority": 6},
    ]
    return Cart(currency="USD", items=items), CompiledRuleIndex.from_snapshot(
        parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    ), SearchBudget(max_nodes=10_000)


def _workload_bundle_heavy(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    rng = random.Random(seed)
    items = tuple(
        CartItem(
            line_id=f"L{i + 1}",
            sku=f"s{i}",
            category="c",
            quantity=1,
            unit_price_minor=rng.choice([1000, 1200, 1500]),
        )
        for i in range(8)
    )
    rules = [
        {
            "rule_id": f"B{i}",
            "name": f"B{i}",
            "rule_type": "bundle_price",
            "components": [
                {"target_scope": "item", "target": f"s{i}", "quantity": 1},
                {"target_scope": "item", "target": f"s{i + 1}", "quantity": 1},
            ],
            "bundle_price_minor": 1600,
            "priority": 10 - (i % 3),
        }
        for i in range(7)
    ] + [
        {"rule_id": "U-ALL", "name": "200 off all", "rule_type": "fixed", "target_scope": "category", "targets": ["c"], "amount_minor": 200, "priority": 3}
    ]
    return Cart(currency="USD", items=items), CompiledRuleIndex.from_snapshot(
        parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    ), SearchBudget(max_nodes=10_000)


def _workload_adversarial_traps(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    rng = random.Random(seed)
    p1 = rng.randint(1500, 2500)
    p2 = rng.randint(800, 1400)
    cart = Cart(
        currency="USD",
        items=(
            CartItem(line_id="L1", sku="shirt", category="app", quantity=2, unit_price_minor=p1),
            CartItem(line_id="L2", sku="cap", category="acc", quantity=1, unit_price_minor=p2),
            CartItem(line_id="L3", sku="sock", category="acc", quantity=1, unit_price_minor=500),
        ),
    )
    rules = [
        {"rule_id": "BND", "name": "Trap", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "shirt", "quantity": 2}, {"target_scope": "item", "target": "cap", "quantity": 1}], "bundle_price_minor": 2 * p1 + p2 - (p2 + 200), "priority": 10},
        {"rule_id": "PCT-S", "name": "50% shirt", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 5000, "priority": 5},
        {"rule_id": "BX-C", "name": "B sock G cap", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["sock"], "buy_quantity": 1, "get_scope": "item", "get_targets": ["cap"], "get_quantity": 1, "priority": 5},
        {"rule_id": "FX-K", "name": "200 off sock", "rule_type": "fixed", "target_scope": "item", "targets": ["sock"], "amount_minor": 200, "priority": 1},
    ]
    return cart, CompiledRuleIndex.from_snapshot(
        parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    ), SearchBudget(max_nodes=10_000)


def _workload_budget_exhaustion(seed: int) -> tuple[Cart, CompiledRuleIndex, SearchBudget | None]:
    cart, idx, _ = _workload_bundle_heavy(seed)
    return cart, idx, SearchBudget(max_nodes=10)


WORKLOADS = {
    "sparse_500_rules_30_lines": (_workload_sparse_500_30, 30),
    "stress_500_rules_30_lines_25ms": (_workload_stress_500_30_anytime, 25),
    "dense_conflicting_6_skus": (_workload_dense_conflicting, 40),
    "bxgy_heavy_overlap": (_workload_bxgy_heavy, 30),
    "bundle_heavy_chain": (_workload_bundle_heavy, 40),
    "adversarial_greedy_traps": (_workload_adversarial_traps, 50),
    "budget_exhaustion_cap_10": (_workload_budget_exhaustion, 40),
}


def _run_single_workload_rep(
    name: str, factory: object, iters: int
) -> dict[str, object]:
    """Execute one independent repetition of a single workload class."""
    w_cart, w_idx, w_budget = factory(0)  # type: ignore[operator]
    optimize_pricing(w_cart, w_idx, CTX, NOW, budget=w_budget)

    gen_ms: list[float] = []
    base_ms: list[float] = []
    bnb_ms: list[float] = []
    mat_ms: list[float] = []
    json_ms: list[float] = []
    e2e_ms: list[float] = []
    nodes_list: list[int] = []
    comp_counts: list[int] = []
    largest_comps: list[int] = []
    statuses: dict[str, int] = {}

    for i in range(iters):
        cart, idx, budget = factory(100 + i)  # type: ignore[operator]
        max_nodes = budget.max_nodes if budget is not None else 10_000
        max_time_ms = budget.max_time_ms if budget is not None else None

        t0 = time.perf_counter()
        deadline = t0 + (max_time_ms / 1000.0) if max_time_ms is not None else None
        cand_gen = generate_candidates(cart, idx, CTX, NOW, deadline_perf=deadline)
        t1 = time.perf_counter()
        gen_ms.append((t1 - t0) * 1000.0)

        base_sel, base_pay = compute_greedy_incumbent(cart, cand_gen.candidates)
        t2 = time.perf_counter()
        base_ms.append((t2 - t1) * 1000.0)

        skip_search = (
            not cand_gen.is_search_space_complete
            and deadline is not None
            and time.perf_counter() >= deadline
        )
        if skip_search or (not cand_gen.candidates and cand_gen.is_search_space_complete):
            best_cands = base_sel
            exhausted = bool(skip_search)
        else:
            plan = build_search_plan(cand_gen.candidates, n_units=len(cart.units))
            decomp = try_solve_decomposed(
                cart=cart,
                cand_gen=cand_gen,
                plan=plan,
                baseline_payable=base_pay,
                baseline_candidates=base_sel,
                max_nodes=max_nodes,
                deadline_perf=deadline,
                run_bnb_fn=_run_branch_and_bound,
                replay_fn=_replay_canonical_execution,
            )
            if decomp.executed:
                best_cands = decomp.best_candidates
                exhausted = decomp.budget_exhausted
                comp_counts.append(decomp.num_components)
                largest_comps.append(decomp.largest_component_size)
            else:
                _, best_cands, _, _, exhausted, _, _ = _run_branch_and_bound(
                    cart=cart,
                    candidates=cand_gen.candidates,
                    init_payable=base_pay,
                    init_candidates=base_sel,
                    init_score=compute_score_key(base_pay, base_sel),
                    max_nodes=max_nodes,
                    deadline_perf=deadline,
                    prebuilt_plan=plan,
                )
        t3 = time.perf_counter()
        bnb_ms.append((t3 - t2) * 1000.0)

        status = (
            OptimalityStatus.INCOMPLETE_CANDIDATES
            if not cand_gen.is_search_space_complete
            else (OptimalityStatus.BUDGET_EXHAUSTED if exhausted else OptimalityStatus.OPTIMAL)
        )
        pre_rej = _classify_unselected_rules(cart, idx, cand_gen, best_cands, status)
        q = materialize_pricing_result(cart, idx, best_cands, pre_rej)
        t4 = time.perf_counter()
        mat_ms.append((t4 - t3) * 1000.0)

        _ = q.model_dump_json()
        t5 = time.perf_counter()
        json_ms.append((t5 - t4) * 1000.0)

        te0 = time.perf_counter()
        res = optimize_pricing(cart, idx, CTX, NOW, budget=budget)
        te1 = time.perf_counter()
        e2e_ms.append((te1 - te0) * 1000.0)
        if res.quote.optimization is not None:
            nodes_list.append(res.quote.optimization.nodes_explored)
            st_name = str(res.quote.optimization.optimality_status)
            statuses[st_name] = statuses.get(st_name, 0) + 1

    return {
        "name": name,
        "iters": iters,
        "gen_ms": gen_ms,
        "base_ms": base_ms,
        "bnb_ms": bnb_ms,
        "mat_ms": mat_ms,
        "json_ms": json_ms,
        "e2e_ms": e2e_ms,
        "nodes": nodes_list,
        "comp_counts": comp_counts,
        "largest_comps": largest_comps,
        "statuses": statuses,
    }


def run_benchmark(reps: int = 3) -> None:
    """Execute `reps` independent benchmark repetitions across all 7 workloads."""
    t_idx0 = time.perf_counter()
    _get_sparse_catalog()
    t_idx1 = time.perf_counter()
    _get_stress_index()
    t_idx2 = time.perf_counter()

    print(
        f"Python: {sys.version.split()[0]} | OS: {platform.platform()} | "
        f"CPU: {platform.processor() or 'unknown'} | Reps: {reps}"
    )
    print(
        f"Snapshot compile+index (500 rules): sparse={(t_idx1 - t_idx0)*1000:.2f} ms | "
        f"stress={(t_idx2 - t_idx1)*1000:.2f} ms"
    )
    print("=" * 96)

    for name, (factory, iters) in WORKLOADS.items():
        all_e2e: list[float] = []
        all_gen: list[float] = []
        all_base: list[float] = []
        all_bnb: list[float] = []
        all_mat: list[float] = []
        all_json: list[float] = []
        all_nodes: list[int] = []
        agg_statuses: dict[str, int] = {}
        run_p50s: list[float] = []
        run_p95s: list[float] = []

        print(f"Workload: {name} (n={iters} per rep)")
        for rep_idx in range(1, reps + 1):
            r = _run_single_workload_rep(name, factory, iters)
            s_e2e = _stats(r["e2e_ms"])  # type: ignore[arg-type]
            s_gen = _stats(r["gen_ms"])  # type: ignore[arg-type]
            s_base = _stats(r["base_ms"])  # type: ignore[arg-type]
            s_bnb = _stats(r["bnb_ms"])  # type: ignore[arg-type]
            s_mat = _stats(r["mat_ms"])  # type: ignore[arg-type]
            s_json = _stats(r["json_ms"])  # type: ignore[arg-type]
            mean_n = statistics.fmean(r["nodes"]) if r["nodes"] else 0.0  # type: ignore[arg-type]
            mean_c = statistics.fmean(r["comp_counts"]) if r["comp_counts"] else 0.0  # type: ignore[arg-type]
            max_lc = max(r["largest_comps"]) if r["largest_comps"] else 0  # type: ignore[arg-type]

            run_p50s.append(s_e2e["p50"])
            run_p95s.append(s_e2e["p95"])
            all_e2e.extend(r["e2e_ms"])  # type: ignore[arg-type]
            all_gen.extend(r["gen_ms"])  # type: ignore[arg-type]
            all_base.extend(r["base_ms"])  # type: ignore[arg-type]
            all_bnb.extend(r["bnb_ms"])  # type: ignore[arg-type]
            all_mat.extend(r["mat_ms"])  # type: ignore[arg-type]
            all_json.extend(r["json_ms"])  # type: ignore[arg-type]
            all_nodes.extend(r["nodes"])  # type: ignore[arg-type]
            for st_k, st_v in r["statuses"].items():  # type: ignore[union-attr]
                agg_statuses[st_k] = agg_statuses.get(st_k, 0) + st_v

            print(
                f"  Rep {rep_idx}: e2e[p50={s_e2e['p50']:6.2f} p95={s_e2e['p95']:6.2f} p99={s_e2e['p99']:6.2f} "
                f"max={s_e2e['max']:6.2f} mean={s_e2e['mean']:6.2f}] | "
                f"gen={s_gen['p50']:5.2f}/{s_gen['p95']:5.2f} base={s_base['p50']:4.2f}/{s_base['p95']:4.2f} "
                f"bnb={s_bnb['p50']:6.2f}/{s_bnb['p95']:6.2f} mat={s_mat['p50']:5.2f} json={s_json['p50']:4.2f} | "
                f"nodes={mean_n:5.1f} comps={mean_c:4.1f}(max_sz={max_lc}) sts={r['statuses']}"
            )

        pooled_e2e = _stats(all_e2e)
        pooled_gen = _stats(all_gen)
        pooled_base = _stats(all_base)
        pooled_bnb = _stats(all_bnb)
        pooled_mat = _stats(all_mat)
        pooled_json = _stats(all_json)
        pooled_nodes = statistics.fmean(all_nodes) if all_nodes else 0.0
        print(
            f"  POOLED (N={len(all_e2e)}): e2e[p50={pooled_e2e['p50']:6.2f} p95={pooled_e2e['p95']:6.2f} "
            f"p99={pooled_e2e['p99']:6.2f} max={pooled_e2e['max']:6.2f} mean={pooled_e2e['mean']:6.2f}] | "
            f"run_p95_range=[{min(run_p95s):.2f}, {max(run_p95s):.2f}] | "
            f"stages_p50(gen={pooled_gen['p50']:.2f}, base={pooled_base['p50']:.2f}, "
            f"bnb={pooled_bnb['p50']:.2f}, mat={pooled_mat['p50']:.2f}, json={pooled_json['p50']:.2f}) | "
            f"mean_nodes={pooled_nodes:.1f} total_sts={agg_statuses}"
        )
        print("-" * 96)


if __name__ == "__main__":
    run_benchmark()
