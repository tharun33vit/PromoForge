"""Hypothesis differential property tests: Branch-and-Bound vs 2^|C| brute-force oracle."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import OptimalityStatus, RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import generate_candidates
from app.engine.optimizer import SearchBudget, optimize_pricing
from app.engine.rule_index import CompiledRuleIndex

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.reference_solver.brute_force import (  # noqa: E402
    brute_force_solve,
    canonical_candidate_sort_key,
)

NOW = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)


@st.composite
def _small_cart_and_rules(draw: st.DrawFn) -> tuple[Cart, list[dict], CustomerContext]:
    skus = ["shirt", "cap", "shoe", "belt"]
    cats = ["apparel", "accessories"]

    n_lines = draw(st.integers(min_value=1, max_value=4))
    items = tuple(
        CartItem(
            line_id=f"L{i + 1}",
            sku=draw(st.sampled_from(skus)),
            category=draw(st.sampled_from(cats)),
            quantity=draw(st.integers(min_value=1, max_value=2)),
            unit_price_minor=draw(st.integers(min_value=0, max_value=3000)),
        )
        for i in range(n_lines)
    )
    cart = Cart(currency="USD", items=items)

    n_rules = draw(st.integers(min_value=1, max_value=6))
    rules: list[dict] = []
    for idx in range(n_rules):
        kind = draw(
            st.sampled_from(
                [
                    "percentage",
                    "fixed",
                    "buy_x_get_y",
                    "bundle_price",
                    "order_spend_threshold",
                    "nth_visit",
                ]
            )
        )
        base: dict = {
            "rule_id": f"R{idx + 1}",
            "name": f"Rule {idx + 1}",
            "stackable": draw(st.booleans()),
            "exclusivity_group": draw(st.sampled_from([None, "G1", "G2"])),
            "priority": draw(st.integers(min_value=0, max_value=10)),
            "validity": {"active": draw(st.sampled_from([True, True, True, False]))},
        }
        if kind == "percentage":
            scope = draw(st.sampled_from(["item", "category"]))
            base.update(
                {
                    "rule_type": "percentage",
                    "target_scope": scope,
                    "targets": [draw(st.sampled_from(skus if scope == "item" else cats))],
                    "percent_bps": draw(st.integers(min_value=100, max_value=10_000)),
                }
            )
        elif kind == "fixed":
            scope = draw(st.sampled_from(["item", "category"]))
            base.update(
                {
                    "rule_type": "fixed",
                    "target_scope": scope,
                    "targets": [draw(st.sampled_from(skus if scope == "item" else cats))],
                    "amount_minor": draw(st.integers(min_value=1, max_value=2500)),
                }
            )
        elif kind == "buy_x_get_y":
            base.update(
                {
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": [draw(st.sampled_from(skus))],
                    "buy_quantity": draw(st.integers(min_value=1, max_value=2)),
                    "get_scope": "item",
                    "get_targets": [draw(st.sampled_from(skus))],
                    "get_quantity": 1,
                }
            )
        elif kind == "bundle_price":
            s1, s2 = draw(st.lists(st.sampled_from(skus), min_size=2, max_size=2, unique=True))
            base.update(
                {
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "item", "target": s1, "quantity": 1},
                        {"target_scope": "item", "target": s2, "quantity": 1},
                    ],
                    "bundle_price_minor": draw(st.integers(min_value=0, max_value=4500)),
                }
            )
        elif kind == "order_spend_threshold":
            reward_kind = draw(st.sampled_from(["fixed", "percentage"]))
            reward = (
                {"kind": "fixed", "amount_minor": draw(st.integers(min_value=1, max_value=2000))}
                if reward_kind == "fixed"
                else {"kind": "percentage", "percent_bps": draw(st.integers(min_value=100, max_value=5000))}
            )
            base.update(
                {
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": draw(st.integers(min_value=0, max_value=6000)),
                    "reward": reward,
                }
            )
        else:
            reward_kind = draw(st.sampled_from(["fixed", "percentage"]))
            reward = (
                {"kind": "fixed", "amount_minor": draw(st.integers(min_value=1, max_value=1500))}
                if reward_kind == "fixed"
                else {"kind": "percentage", "percent_bps": draw(st.integers(min_value=100, max_value=5000))}
            )
            base.update(
                {
                    "rule_type": "nth_visit",
                    "nth_visit": draw(st.integers(min_value=1, max_value=3)),
                    "reward": reward,
                }
            )
        rules.append(base)

    ctx = CustomerContext(
        customer_id="cust-prop-opt",
        monthly_visit_count=draw(st.integers(min_value=1, max_value=3)),
    )
    return cart, rules, ctx


@settings(max_examples=220, deadline=None)
@given(data=_small_cart_and_rules())
def test_optimizer_matches_bruteforce_oracle_and_preserves_invariants(
    data: tuple[Cart, list[dict], CustomerContext],
) -> None:
    """Every random small instance with |C| <= 14 must match monolithic and brute force identically."""
    cart, rules, ctx = data
    snapshot = parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    index = CompiledRuleIndex.from_snapshot(snapshot)
    gen = generate_candidates(cart, index, ctx, NOW)

    if len(gen.candidates) > 14 or not gen.is_search_space_complete:
        return

    res1 = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=True)
    res2 = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=True)
    res_mono = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=False)
    bf = brute_force_solve(cart, gen.candidates, max_candidates=14)

    q = res1.quote
    meta = q.optimization
    assert meta is not None

    # Exact global optimality & canonical tie-breaking match brute-force oracle & monolithic solver
    assert q.final_total_minor == bf.best_payable_minor == res_mono.quote.final_total_minor
    assert (
        tuple(sorted(res1.selected_candidates, key=canonical_candidate_sort_key))
        == bf.best_candidates
        == tuple(sorted(res_mono.selected_candidates, key=canonical_candidate_sort_key))
    )
    assert q.lines == res_mono.quote.lines
    assert q.trace == res_mono.quote.trace
    assert meta.optimality_status == res_mono.quote.optimization.optimality_status  # type: ignore[union-attr]
    assert q.final_total_minor <= res1.baseline_final_total_minor

    # Determinism across repeated runs
    assert res1.quote.final_total_minor == res2.quote.final_total_minor
    assert res1.quote.lines == res2.quote.lines
    assert res1.quote.trace == res2.quote.trace
    assert res2.quote.optimization is not None
    assert meta.nodes_explored == res2.quote.optimization.nodes_explored
    assert meta.pruned_branches == res2.quote.optimization.pruned_branches
    assert meta.best_lower_bound_minor == res2.quote.optimization.best_lower_bound_minor
    assert meta.optimality_gap_minor == res2.quote.optimization.optimality_gap_minor

    # Trace completeness
    applied_ids = {a.rule for a in q.trace.applied}
    rejected_ids = {r.rule for r in q.trace.rejected}
    assert applied_ids.isdisjoint(rejected_ids)
    assert applied_ids | rejected_ids == {r.rule_id for r in snapshot.rules}

    if gen.candidates:
        assert meta.optimality_status == OptimalityStatus.OPTIMAL
        assert meta.best_lower_bound_minor == bf.best_payable_minor
        assert meta.optimality_gap_minor == 0
    else:
        assert meta.optimality_status == OptimalityStatus.NO_PROMOTIONS
        assert meta.best_lower_bound_minor == cart.subtotal_minor
        assert meta.optimality_gap_minor == 0


@st.composite
def _decomposable_multi_component_case(
    draw: st.DrawFn,
) -> tuple[Cart, list[dict], CustomerContext]:
    skus = [f"s{i}" for i in range(6)]
    cats = ["c0", "c1", "c2"]
    excls = [None, "E1", "E2", "E3", "E4", "E5", "E6"]

    n_lines = draw(st.integers(min_value=3, max_value=6))
    chosen = draw(st.lists(st.sampled_from(skus), min_size=n_lines, max_size=n_lines, unique=True))
    items = tuple(
        CartItem(
            line_id=f"L{i + 1}",
            sku=sku,
            category=cats[i % len(cats)],
            quantity=draw(st.integers(min_value=1, max_value=2)),
            unit_price_minor=draw(st.integers(min_value=1500, max_value=4000)),
        )
        for i, sku in enumerate(chosen)
    )
    cart = Cart(currency="USD", items=items)

    n_rules = draw(st.integers(min_value=2, max_value=8))
    rules: list[dict] = []
    for idx in range(n_rules):
        kind = draw(
            st.sampled_from(["percentage", "fixed", "buy_x_get_y", "bundle_price", "order_spend_threshold"])
        )
        base: dict = {
            "rule_id": f"D{idx + 1}",
            "name": f"D {idx + 1}",
            "stackable": draw(st.booleans()),
            "exclusivity_group": draw(st.sampled_from(excls)),
            "priority": draw(st.integers(min_value=0, max_value=10)),
        }
        if kind == "percentage":
            base.update({
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": [draw(st.sampled_from(chosen))],
                "percent_bps": draw(st.integers(min_value=500, max_value=4000)),
            })
        elif kind == "fixed":
            base.update({
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": [draw(st.sampled_from(chosen))],
                "amount_minor": draw(st.integers(min_value=50, max_value=800)),
            })
        elif kind == "buy_x_get_y":
            s_buy = draw(st.sampled_from(chosen))
            s_get = draw(st.sampled_from(chosen))
            base.update({
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": [s_buy],
                "buy_quantity": 1,
                "get_scope": "item",
                "get_targets": [s_get],
                "get_quantity": 1,
            })
        elif kind == "bundle_price":
            s1, s2 = draw(st.lists(st.sampled_from(chosen), min_size=2, max_size=2, unique=True))
            base.update({
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": s1, "quantity": 1},
                    {"target_scope": "item", "target": s2, "quantity": 1},
                ],
                "bundle_price_minor": draw(st.integers(min_value=1000, max_value=4000)),
            })
        else:
            base.update({
                "rule_type": "order_spend_threshold",
                "threshold_minor": draw(st.integers(min_value=0, max_value=3000)),
                "reward": {"kind": "fixed", "amount_minor": draw(st.integers(min_value=100, max_value=600))},
                "stackable": True,
            })
        rules.append(base)
    return cart, rules, CustomerContext(customer_id="cust-decomp-prop")


@settings(max_examples=120, deadline=None)
@given(data=_decomposable_multi_component_case())
def test_decomposed_matches_monolithic_across_multi_component_k6_carts(
    data: tuple[Cart, list[dict], CustomerContext],
) -> None:
    """Decomposed solver must match monolithic BnB across larger K<=6 multi-component carts."""
    cart, rules, ctx = data
    snapshot = parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    index = CompiledRuleIndex.from_snapshot(snapshot)
    res_dec = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=True)
    res_mono = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=False)

    assert res_dec.optimal_final_total_minor == res_mono.optimal_final_total_minor
    assert res_dec.selected_candidates == res_mono.selected_candidates
    assert res_dec.quote.lines == res_mono.quote.lines
    assert res_dec.quote.trace == res_mono.quote.trace
    assert res_dec.quote.optimization is not None and res_mono.quote.optimization is not None
    assert (
        res_dec.quote.optimization.optimality_status
        == res_mono.quote.optimization.optimality_status
    )


@settings(max_examples=80, deadline=None)
@given(data=_small_cart_and_rules(), max_nodes=st.integers(min_value=1, max_value=5))
def test_budget_exhausted_lb_always_bounds_bruteforce_optimum(
    data: tuple[Cart, list[dict], CustomerContext],
    max_nodes: int,
) -> None:
    """When budget stops early, global_lb <= OPT <= incumbent and WORSE_TOTAL is absent."""
    cart, rules, ctx = data
    snapshot = parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
    index = CompiledRuleIndex.from_snapshot(snapshot)
    gen = generate_candidates(cart, index, ctx, NOW)

    if len(gen.candidates) > 14 or not gen.is_search_space_complete:
        return

    res = optimize_pricing(cart, index, ctx, NOW, budget=SearchBudget(max_nodes=max_nodes))
    bf = brute_force_solve(cart, gen.candidates, max_candidates=14)
    meta = res.quote.optimization
    assert meta is not None

    assert meta.nodes_explored <= max_nodes
    assert bf.best_payable_minor <= res.optimal_final_total_minor <= res.baseline_final_total_minor
    assert meta.best_lower_bound_minor is not None
    assert meta.best_lower_bound_minor <= bf.best_payable_minor
    assert meta.optimality_gap_minor == res.optimal_final_total_minor - meta.best_lower_bound_minor

    if meta.optimality_status == OptimalityStatus.BUDGET_EXHAUSTED:
        assert RejectionReason.WORSE_TOTAL not in {r.reason for r in res.quote.trace.rejected}
