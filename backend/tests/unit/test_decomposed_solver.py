"""Focused unit and adversarial tests for Exclusivity-Conditioned Component Decomposition."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import OptimalityStatus, RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import generate_candidates
from app.engine.decomposed_solver import can_use_decomposition, try_solve_decomposed
from app.engine.optimizer import (
    SearchBudget,
    _replay_canonical_execution,
    _run_branch_and_bound,
    compute_greedy_incumbent,
    optimize_pricing,
)
from app.engine.rule_index import CompiledRuleIndex
from app.engine.search_state import build_search_plan
from app.financial.refunds import calculate_partial_returns_from_quantities

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.benchmarks.phase3_benchmark import _workload_sparse_500_30  # noqa: E402
from harness.reference_solver.brute_force import (  # noqa: E402
    brute_force_solve,
    canonical_candidate_sort_key,
)

NOW = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="cust-decomp")


def _check_parity_against_mono_and_bf(
    cart: Cart,
    rules: list[dict],
    *,
    expect_decomposed: bool | None = None,
    budget: SearchBudget | None = None,
) -> tuple:
    snap = parse_rule_set_snapshot(
        {"version": 1, "currency": cart.currency, "rules": rules}
    )
    index = CompiledRuleIndex.from_snapshot(snap)
    cg = generate_candidates(cart, index, CTX, NOW)
    plan = build_search_plan(cg.candidates, n_units=len(cart.units))
    max_nodes = budget.max_nodes if budget is not None else 10_000
    if expect_decomposed is not None:
        assert (
            can_use_decomposition(
                cart=cart, cand_gen=cg, plan=plan, max_nodes=max_nodes
            )
            is expect_decomposed
        )

    res_dec = optimize_pricing(
        cart, index, CTX, NOW, budget=budget, enable_decomposition=True
    )
    res_mono = optimize_pricing(
        cart, index, CTX, NOW, budget=budget, enable_decomposition=False
    )
    assert res_dec.optimal_final_total_minor == res_mono.optimal_final_total_minor
    assert res_dec.selected_candidates == res_mono.selected_candidates
    assert res_dec.quote.lines == res_mono.quote.lines
    assert res_dec.quote.trace == res_mono.quote.trace

    if len(cg.candidates) <= 14 and cg.is_search_space_complete and budget is None:
        bf = brute_force_solve(cart, cg.candidates)
        assert res_dec.optimal_final_total_minor == bf.best_payable_minor
        assert (
            tuple(sorted(res_dec.selected_candidates, key=canonical_candidate_sort_key))
            == bf.best_candidates
        )
    return res_dec, res_mono


class TestDecomposedSolverPreconditionsAndExactness:
    """Verify preconditions, local unit remapping, K=0..6 bounds, ties, and fallbacks."""

    def test_zero_exclusivity_groups_and_local_high_unit_index_remapping(self) -> None:
        # Components on units 0..1 and high indices 8..11 (including BXGY buy+reward tiers + stackable)
        cart = Cart(
            currency="USD",
            items=tuple(
                [
                    CartItem(line_id=f"L{i}", sku=f"pad{i}", category="pad", quantity=1, unit_price_minor=1000)
                    for i in range(8)
                ]
                + [
                    CartItem(line_id="L_HI_A", sku="jacket", category="app", quantity=2, unit_price_minor=3000),
                    CartItem(line_id="L_HI_B", sku="tee", category="app", quantity=2, unit_price_minor=1500),
                ]
            ),
        )
        rules = [
            {
                "rule_id": "PAD0",
                "name": "300 off pad0",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["pad0"],
                "amount_minor": 300,
            },
            {
                "rule_id": "BX-HI",
                "name": "B1G1 apparel",
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": ["jacket"],
                "buy_quantity": 1,
                "get_scope": "item",
                "get_targets": ["tee"],
                "get_quantity": 1,
                "priority": 10,
            },
            {
                "rule_id": "ST-HI",
                "name": "20% off jacket",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["jacket"],
                "percent_bps": 2000,
                "stackable": True,
                "priority": 5,
            },
        ]
        res_dec, _ = _check_parity_against_mono_and_bf(
            cart, rules, expect_decomposed=True
        )
        # Refund conservation still holds after local->global remapping
        r1 = calculate_partial_returns_from_quantities(res_dec.quote, {"L_HI_A": 1, "L_HI_B": 2})
        r2 = calculate_partial_returns_from_quantities(
            res_dec.quote,
            {"L_HI_A": 1, **{f"L{i}": 1 for i in range(8)}},
            prior_returned_quantities={"L_HI_A": 1, "L_HI_B": 2},
        )
        assert r1.total_refund_minor + r2.total_refund_minor == res_dec.optimal_final_total_minor

    def test_maximum_six_exclusivity_groups_runs_and_seven_falls_back(self) -> None:
        def _make_k_case(k: int) -> tuple[Cart, list[dict]]:
            cart = Cart(
                currency="USD",
                items=tuple(
                    CartItem(
                        line_id=f"L{i}",
                        sku=f"sku{i}",
                        category="cat",
                        quantity=1,
                        unit_price_minor=2000,
                    )
                    for i in range(k + 1)
                ),
            )
            rules = []
            for g in range(k):
                rules.append(
                    {
                        "rule_id": f"G{g}-A",
                        "name": f"G{g} A",
                        "rule_type": "fixed",
                        "target_scope": "item",
                        "targets": [f"sku{g}"],
                        "amount_minor": 400 + g * 10,
                        "exclusivity_group": f"EX{g}",
                    }
                )
                rules.append(
                    {
                        "rule_id": f"G{g}-B",
                        "name": f"G{g} B",
                        "rule_type": "fixed",
                        "target_scope": "item",
                        "targets": [f"sku{g + 1}"],
                        "amount_minor": 600 + g * 10,
                        "exclusivity_group": f"EX{g}",
                    }
                )
            return cart, rules

        cart6, rules6 = _make_k_case(6)
        _check_parity_against_mono_and_bf(cart6, rules6, expect_decomposed=True)

        cart7, rules7 = _make_k_case(7)
        _check_parity_against_mono_and_bf(cart7, rules7, expect_decomposed=False)

    def test_cross_component_equal_saving_tie_breaking_parity(self) -> None:
        # Two disjoint units sharing EX1 with identical savings across pairs -> ScoreKey must match
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s1", category="c", quantity=1, unit_price_minor=2000),
                CartItem(line_id="L2", sku="s2", category="c", quantity=1, unit_price_minor=2000),
                CartItem(line_id="L3", sku="s3", category="c", quantity=1, unit_price_minor=2000),
            ),
        )
        rules = [
            {"rule_id": "R-B", "name": "R-B", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 500, "exclusivity_group": "EX1", "priority": 5},
            {"rule_id": "R-A", "name": "R-A", "rule_type": "fixed", "target_scope": "item", "targets": ["s2"], "amount_minor": 500, "exclusivity_group": "EX1", "priority": 5},
            {"rule_id": "R-Z", "name": "R-Z", "rule_type": "fixed", "target_scope": "item", "targets": ["s3"], "amount_minor": 500, "exclusivity_group": "EX1", "priority": 10},
            {"rule_id": "O-2", "name": "O-2", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 200}, "exclusivity_group": "EX2", "stackable": True, "priority": 4},
            {"rule_id": "O-1", "name": "O-1", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 200}, "exclusivity_group": "EX2", "stackable": True, "priority": 9},
        ]
        res, _ = _check_parity_against_mono_and_bf(cart, rules, expect_decomposed=True)
        assert [a.rule for a in res.quote.trace.applied] == ["R-Z", "O-1"]

    def test_safe_margin_boundaries_toggle_decomposition_and_preserve_optimality(self) -> None:
        # Cart subtotal 2000; unit saving UB = 500 -> rem_floor = 1500
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s1", category="c", quantity=1, unit_price_minor=1000),
                CartItem(line_id="L2", sku="s2", category="c", quantity=1, unit_price_minor=1000),
            ),
        )
        # Exact threshold boundary: 1500 == 1500 -> safe; 1501 > 1500 -> falls back
        rules_eq = [
            {"rule_id": "U1", "name": "U1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 500},
            {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 1500, "reward": {"kind": "fixed", "amount_minor": 300}, "stackable": True},
        ]
        _check_parity_against_mono_and_bf(cart, rules_eq, expect_decomposed=True)

        rules_over_thresh = [
            {"rule_id": "U1", "name": "U1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 500},
            {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 1501, "reward": {"kind": "fixed", "amount_minor": 300}, "stackable": True},
        ]
        _check_parity_against_mono_and_bf(cart, rules_over_thresh, expect_decomposed=False)

        # Fixed saturation boundary: rem_floor 1500 > 1499 -> safe; rem_floor 1500 <= 1500 -> falls back
        rules_sat_safe = [
            {"rule_id": "U1", "name": "U1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 500},
            {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 1499}, "stackable": True},
        ]
        _check_parity_against_mono_and_bf(cart, rules_sat_safe, expect_decomposed=True)

        rules_sat_hit = [
            {"rule_id": "U1", "name": "U1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 500},
            {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 1500}, "stackable": True},
        ]
        _check_parity_against_mono_and_bf(cart, rules_sat_hit, expect_decomposed=False)

        # Non-stackable order or order percentage -> falls back cleanly
        rules_ns_ord = [
            {"rule_id": "U1", "name": "U1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 500},
            {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 600}, "stackable": False},
        ]
        _check_parity_against_mono_and_bf(cart, rules_ns_ord, expect_decomposed=False)

    def test_multi_order_sequential_threshold_drop_falls_back(self) -> None:
        # G18-style cascade: O1 deducts 1000 before O2 checks threshold 3500
        cart = Cart(
            currency="USD",
            items=(CartItem(line_id="L1", sku="s1", category="c", quantity=1, unit_price_minor=4000),),
        )
        rules = [
            {"rule_id": "O1", "name": "O1", "rule_type": "order_spend_threshold", "threshold_minor": 3000, "reward": {"kind": "fixed", "amount_minor": 1000}, "stackable": True, "priority": 10},
            {"rule_id": "O2", "name": "O2", "rule_type": "order_spend_threshold", "threshold_minor": 3500, "reward": {"kind": "fixed", "amount_minor": 500}, "stackable": True, "priority": 5},
        ]
        _check_parity_against_mono_and_bf(cart, rules, expect_decomposed=False)

    def test_strict_prefix_saturation_and_pct_rounding_tie_fall_back(self) -> None:
        # Counterexample D1/D2/D3: D1(5% NS, prio=0) + D3(B1G1 ST, prio=1) saturate u0
        cart_bxgy = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s0", category="c", quantity=1, unit_price_minor=1500),
                CartItem(line_id="L2", sku="s1", category="c", quantity=1, unit_price_minor=1500),
            ),
        )
        rules_bxgy = [
            {"rule_id": "D1", "name": "D1", "rule_type": "percentage", "target_scope": "item", "targets": ["s0"], "percent_bps": 500, "stackable": False, "priority": 0},
            {"rule_id": "D2", "name": "D2", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 200}, "stackable": True, "priority": 0},
            {"rule_id": "D3", "name": "D3", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["s1"], "buy_quantity": 1, "get_scope": "item", "get_targets": ["s0"], "get_quantity": 1, "stackable": True, "priority": 1},
        ]
        _check_parity_against_mono_and_bf(cart_bxgy, rules_bxgy, expect_decomposed=False)

        # Rounding absorption: p=60% ST + fixed(1) NS on R=10 -> both save 6 vs 1+5=6
        cart_rnd = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s0", category="c", quantity=1, unit_price_minor=10),
                CartItem(line_id="L2", sku="s1", category="c", quantity=1, unit_price_minor=500),
            ),
        )
        rules_rnd = [
            {"rule_id": "A_NS", "name": "A_NS", "rule_type": "fixed", "target_scope": "item", "targets": ["s0"], "amount_minor": 1, "stackable": False, "priority": 0},
            {"rule_id": "C_PCT", "name": "C_PCT", "rule_type": "percentage", "target_scope": "item", "targets": ["s0"], "percent_bps": 6000, "stackable": True, "priority": 1},
            {"rule_id": "B_ORD", "name": "B_ORD", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 100}, "stackable": True, "priority": 0},
        ]
        _check_parity_against_mono_and_bf(cart_rnd, rules_rnd, expect_decomposed=False)

    def test_decomposed_sparse_30_carts_parity_and_budget_fallback(self) -> None:
        # Exact bit-for-bit parity between decomposed and monolithic across sparse 500-rule carts
        for seed in range(100, 110):
            cart, idx, budget = _workload_sparse_500_30(seed)
            res_dec = optimize_pricing(cart, idx, CTX, NOW, budget=budget, enable_decomposition=True)
            res_mono = optimize_pricing(cart, idx, CTX, NOW, budget=budget, enable_decomposition=False)
            assert res_dec.optimal_final_total_minor == res_mono.optimal_final_total_minor
            assert res_dec.selected_candidates == res_mono.selected_candidates
            assert res_dec.quote.lines == res_mono.quote.lines
            assert res_dec.quote.trace == res_mono.quote.trace

        # Mid-decomposition budget exhaustion produces valid LB and never emits WORSE_TOTAL
        cart, idx, _ = _workload_sparse_500_30(107)
        cg = generate_candidates(cart, idx, CTX, NOW)
        plan = build_search_plan(cg.candidates, n_units=len(cart.units))
        base_sel, base_pay = compute_greedy_incumbent(cart, cg.candidates)
        decomp_exh = try_solve_decomposed(
            cart=cart,
            cand_gen=cg,
            plan=plan,
            baseline_payable=base_pay,
            baseline_candidates=base_sel,
            max_nodes=max(64, len(cg.candidates)),
            deadline_perf=0.0,  # Immediate deadline
            run_bnb_fn=_run_branch_and_bound,
            replay_fn=_replay_canonical_execution,
        )
        assert decomp_exh.executed is True
        assert decomp_exh.budget_exhausted is True
        assert decomp_exh.abort_node_lb is not None
        assert decomp_exh.abort_node_lb <= decomp_exh.best_payable_minor

        # Tight time budget on full optimize_pricing handles timeout without incomplete OPTIMAL
        res_tight = optimize_pricing(
            cart, idx, CTX, NOW, budget=SearchBudget(max_nodes=10_000, max_time_ms=0.0001)
        )
        assert res_tight.quote.optimization is not None
        assert res_tight.quote.optimization.optimality_status in (
            OptimalityStatus.INCOMPLETE_CANDIDATES,
            OptimalityStatus.BUDGET_EXHAUSTED,
        )
        assert RejectionReason.WORSE_TOTAL not in {
            r.reason for r in res_tight.quote.trace.rejected
        }
