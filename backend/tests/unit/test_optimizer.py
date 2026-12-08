"""Unit and adversarial tests for the Phase 3 Branch-and-Bound optimizer."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys

import pytest

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import OptimalityStatus, RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import generate_candidates
from app.engine.optimizer import SearchBudget, compute_greedy_incumbent, optimize_pricing
from app.engine.rule_index import CompiledRuleIndex

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from harness.reference_solver.brute_force import (  # noqa: E402
    brute_force_solve,
    canonical_candidate_sort_key,
)

NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="cust-opt")


def _opt(
    cart: Cart,
    rules: list[dict],
    *,
    customer: CustomerContext = CTX,
    budget: SearchBudget | None = None,
    max_candidates_per_rule: int = 1024,
    max_total_candidates: int = 4096,
):
    snap = parse_rule_set_snapshot(
        {"version": 1, "currency": cart.currency, "rules": rules}
    )
    index = CompiledRuleIndex.from_snapshot(snap)
    return optimize_pricing(
        cart,
        index,
        customer,
        NOW,
        budget=budget,
        max_candidates_per_rule=max_candidates_per_rule,
        max_total_candidates=max_total_candidates,
    )


class TestOptimizerCoreAndBaselineComparison:
    """Verify Branch-and-Bound beats greedy traps and preserves all invariants."""

    def test_no_promotions_on_empty_or_unmatched_cart(self) -> None:
        empty_cart = Cart(currency="USD", items=())
        res_empty = _opt(empty_cart, [])
        assert res_empty.quote.final_total_minor == 0
        assert res_empty.quote.optimization is not None
        assert res_empty.quote.optimization.optimality_status == OptimalityStatus.NO_PROMOTIONS
        assert res_empty.quote.optimization.nodes_explored == 0
        assert res_empty.quote.optimization.best_lower_bound_minor == 0
        assert res_empty.quote.optimization.optimality_gap_minor == 0

        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=1500,
                ),
            ),
        )
        res_unmatched = _opt(
            cart,
            [
                {
                    "rule_id": "OTHER",
                    "name": "Other SKU",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["cap"],
                    "amount_minor": 500,
                }
            ],
        )
        assert res_unmatched.quote.final_total_minor == 1500
        assert res_unmatched.quote.optimization is not None
        assert (
            res_unmatched.quote.optimization.optimality_status
            == OptimalityStatus.NO_PROMOTIONS
        )
        assert [
            (r.rule, r.reason) for r in res_unmatched.quote.trace.rejected
        ] == [("OTHER", RejectionReason.NO_MATCHING_UNITS)]

    def test_beats_greedy_priority_trap_and_emits_worse_total(self) -> None:
        # Subtotal: 3*1000 + 2000 = 5000. Greedy picks BXGY (1000) + WORSE? Actually:
        # High priority X (Buy 2 shirts get cap 1000 free, saving 1000) blocks Y (40% off shirts = 1200) ->
        # Actually use Y saving 1600 vs X saving 1000 (4000 subtotal):
        # 2*2000 + 1000 = 5000: X saves 1000 (payable 4000); Y saves 1600 (payable 3400)
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=2,
                    unit_price_minor=2000,
                ),
                CartItem(
                    line_id="L2",
                    sku="cap",
                    category="accessories",
                    quantity=1,
                    unit_price_minor=1000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "X",
                "name": "Buy 2 shirts get cap",
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": ["shirt"],
                "buy_quantity": 2,
                "get_scope": "item",
                "get_targets": ["cap"],
                "get_quantity": 1,
                "priority": 10,
            },
            {
                "rule_id": "Y",
                "name": "40% off shirts",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 4000,
                "priority": 5,
            },
        ]
        res = _opt(cart, rules)
        assert res.baseline_final_total_minor == 4000
        assert res.optimal_final_total_minor == 3400
        assert res.savings_over_baseline_minor == 600
        assert res.quote.optimization is not None
        assert res.quote.optimization.optimality_status == OptimalityStatus.OPTIMAL
        assert res.quote.optimization.optimality_gap_minor == 0
        assert [a.rule for a in res.quote.trace.applied] == ["Y"]
        assert [(r.rule, r.reason) for r in res.quote.trace.rejected] == [
            ("X", RejectionReason.WORSE_TOTAL)
        ]

    def test_bxgy_equal_price_buy_unit_plus_stackable_picks_optimal_pairing(self) -> None:
        # polo=2000, tee=2000; BXGY non-stackable B1G1 apparel + stackable 50% off polo.
        # Optimal picks (buy polo, free tee) -> 1000 payable (saving 3000) vs 2000.
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="polo",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=2000,
                ),
                CartItem(
                    line_id="L2",
                    sku="tee",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "BXGY",
                "name": "B1G1 apparel",
                "rule_type": "buy_x_get_y",
                "buy_scope": "category",
                "buy_targets": ["apparel"],
                "buy_quantity": 1,
                "get_scope": "category",
                "get_targets": ["apparel"],
                "get_quantity": 1,
                "priority": 10,
                "stackable": False,
            },
            {
                "rule_id": "ST-POLO",
                "name": "50% off polo",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["polo"],
                "percent_bps": 5000,
                "priority": 5,
                "stackable": True,
            },
        ]
        res = _opt(cart, rules)
        assert res.optimal_final_total_minor == 1000
        assert sorted(a.rule for a in res.quote.trace.applied) == ["BXGY", "ST-POLO"]

    def test_canonical_tie_breaking_picks_higher_priority_then_lexicographical_id(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "B-RULE",
                "name": "B rule",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 500,
                "priority": 5,
            },
            {
                "rule_id": "A-RULE",
                "name": "A rule",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 500,
                "priority": 5,
            },
            {
                "rule_id": "Z-HI",
                "name": "Z hi prio",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 500,
                "priority": 10,
            },
        ]
        res = _opt(cart, rules)
        assert res.optimal_final_total_minor == 1500
        assert [a.rule for a in res.quote.trace.applied] == ["Z-HI"]

        # Without Z-HI, A-RULE beats B-RULE lexicographically at equal priority
        res2 = _opt(cart, rules[:2])
        assert res2.optimal_final_total_minor == 1500
        assert [a.rule for a in res2.quote.trace.applied] == ["A-RULE"]

    def test_exclusivity_threshold_and_zero_saving_trace_distinguished_from_worse_total(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "WIN",
                "name": "100% off shirt",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 10_000,
                "exclusivity_group": "G1",
                "priority": 10,
                "stackable": False,
            },
            {
                "rule_id": "EXCL-LOSER",
                "name": "In G1",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 500,
                "exclusivity_group": "G1",
                "priority": 5,
            },
            {
                "rule_id": "ZERO-STACK",
                "name": "Stackable $1 off shirt",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 100,
                "stackable": True,
                "priority": 4,
            },
            {
                "rule_id": "ORD-MISS",
                "name": "$5 off >= $10",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 1000,
                "reward": {"kind": "fixed", "amount_minor": 500},
                "stackable": True,
                "priority": 3,
            },
        ]
        res = _opt(cart, rules)
        assert res.optimal_final_total_minor == 0
        rej = {r.rule: r.reason for r in res.quote.trace.rejected}
        assert rej == {
            "EXCL-LOSER": "exclusive_with WIN",
            "ZERO-STACK": RejectionReason.ZERO_SAVING,
            "ORD-MISS": RejectionReason.BELOW_THRESHOLD,
        }
        assert RejectionReason.WORSE_TOTAL not in rej.values()

    def test_budget_exhaustion_reports_exact_gap_and_forbids_worse_total(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s1", category="c", quantity=1, unit_price_minor=1000),
                CartItem(line_id="L2", sku="s2", category="c", quantity=1, unit_price_minor=1000),
                CartItem(line_id="L3", sku="s3", category="c", quantity=1, unit_price_minor=1000),
                CartItem(line_id="L4", sku="s4", category="c", quantity=1, unit_price_minor=1000),
            ),
        )
        rules = [
            {
                "rule_id": "B2",
                "name": "B2",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "s2", "quantity": 1},
                    {"target_scope": "item", "target": "s3", "quantity": 1},
                ],
                "bundle_price_minor": 1300,
                "priority": 10,
            },
            {
                "rule_id": "B1",
                "name": "B1",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "s1", "quantity": 1},
                    {"target_scope": "item", "target": "s2", "quantity": 1},
                ],
                "bundle_price_minor": 1400,
                "priority": 8,
            },
            {
                "rule_id": "B3",
                "name": "B3",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "s3", "quantity": 1},
                    {"target_scope": "item", "target": "s4", "quantity": 1},
                ],
                "bundle_price_minor": 1400,
                "priority": 8,
            },
            {
                "rule_id": "U1",
                "name": "U1",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["s1"],
                "amount_minor": 100,
                "priority": 5,
            },
            {
                "rule_id": "U4",
                "name": "U4",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["s4"],
                "amount_minor": 100,
                "priority": 5,
            },
        ]
        res = _opt(cart, rules, budget=SearchBudget(max_nodes=1))
        meta = res.quote.optimization
        assert meta is not None
        assert meta.optimality_status == OptimalityStatus.BUDGET_EXHAUSTED
        assert meta.nodes_explored == 1
        assert res.optimal_final_total_minor == 3100
        assert meta.best_lower_bound_minor == 2700
        assert meta.optimality_gap_minor == 400
        rej = {r.rule: r.reason for r in res.quote.trace.rejected}
        assert rej == {
            "B1": RejectionReason.UNIT_CONFLICT,
            "B3": RejectionReason.UNIT_CONFLICT,
        }
        assert RejectionReason.WORSE_TOTAL not in rej.values()

    def test_incomplete_candidates_clears_lb_and_gap_and_forbids_worse_total(self) -> None:
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=10,
                    unit_price_minor=1000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "B4G2",
                "name": "Buy 4 Get 2",
                "currency": "INR",
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": ["shirt"],
                "buy_quantity": 4,
                "get_scope": "item",
                "get_targets": ["shirt"],
                "get_quantity": 2,
            }
        ]
        res = _opt(cart, rules, max_candidates_per_rule=64)
        meta = res.quote.optimization
        assert meta is not None
        assert meta.optimality_status == OptimalityStatus.INCOMPLETE_CANDIDATES
        assert meta.best_lower_bound_minor is None
        assert meta.optimality_gap_minor is None
        assert res.optimal_final_total_minor == 8000

    def test_invalid_search_budget_rejected(self) -> None:
        with pytest.raises(ValueError):
            SearchBudget(max_nodes=0)
        with pytest.raises(ValueError):
            SearchBudget(max_nodes=True)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            SearchBudget(max_nodes=10, max_time_ms=0.0)

    def test_determinism_1000_runs_identical_quote_trace_and_metrics(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="shirt", category="apparel", quantity=2, unit_price_minor=2000),
                CartItem(line_id="L2", sku="cap", category="accessories", quantity=1, unit_price_minor=1000),
            ),
        )
        rules = [
            {
                "rule_id": "X",
                "name": "B2G1",
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": ["shirt"],
                "buy_quantity": 2,
                "get_scope": "item",
                "get_targets": ["cap"],
                "get_quantity": 1,
                "priority": 10,
            },
            {
                "rule_id": "Y",
                "name": "40% shirts",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 4000,
                "priority": 5,
            },
        ]
        snap = parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
        index = CompiledRuleIndex.from_snapshot(snap)
        first = optimize_pricing(cart, index, CTX, NOW)
        first_opt = first.quote.optimization
        assert first_opt is not None

        for _ in range(1000):
            nxt = optimize_pricing(cart, index, CTX, NOW)
            assert nxt.quote.final_total_minor == first.quote.final_total_minor
            assert nxt.quote.lines == first.quote.lines
            assert nxt.quote.trace == first.quote.trace
            nxt_opt = nxt.quote.optimization
            assert nxt_opt is not None
            assert nxt_opt.nodes_explored == first_opt.nodes_explored
            assert nxt_opt.pruned_branches == first_opt.pruned_branches
            assert nxt_opt.candidates_considered == first_opt.candidates_considered
            assert nxt_opt.optimality_status == first_opt.optimality_status
            assert nxt_opt.best_lower_bound_minor == first_opt.best_lower_bound_minor
            assert nxt_opt.optimality_gap_minor == first_opt.optimality_gap_minor

    def test_time_budget_interrupting_candidate_generation_returns_incomplete_without_fabricated_lb(
        self,
    ) -> None:
        cart = Cart(
            currency="USD",
            items=tuple(
                CartItem(
                    line_id=f"L{i}",
                    sku=f"sku{i}",
                    category="cat",
                    quantity=1,
                    unit_price_minor=1000,
                )
                for i in range(20)
            ),
        )
        rules = [
            {
                "rule_id": f"R{i:02d}",
                "name": f"Rule {i}",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": [f"sku{i % 20}"],
                "amount_minor": 100 + i,
            }
            for i in range(40)
        ]
        res = _opt(cart, rules, budget=SearchBudget(max_nodes=10_000, max_time_ms=0.0001))
        meta = res.quote.optimization
        assert meta is not None
        assert meta.optimality_status == OptimalityStatus.INCOMPLETE_CANDIDATES
        assert meta.best_lower_bound_minor is None
        assert meta.optimality_gap_minor is None
        assert res.quote.final_total_minor <= res.baseline_final_total_minor
        assert RejectionReason.WORSE_TOTAL not in {
            r.reason for r in res.quote.trace.rejected
        }
        applied_ids = {a.rule for a in res.quote.trace.applied}
        rejected_ids = {r.rule for r in res.quote.trace.rejected}
        assert applied_ids.isdisjoint(rejected_ids)
        assert applied_ids | rejected_ids == {r["rule_id"] for r in rules}

    def test_forced_commit_dominance_does_not_skip_tight_threshold_or_rounding_tie(
        self,
    ) -> None:
        # Unit price 1000: NS fixed 500 vs NS fixed 200; stackable 50% off same unit;
        # Order threshold 700 saving 600: picking NS 500 -> rem 500 -> 50% -> 250 (< 700!),
        # whereas picking NS 200 -> rem 800 -> 50% -> 400 (still < 700), wait SKIP NS -> 1000 ->
        # stackable 50% gives 500; make stackable 20% + NS 500 vs SKIP:
        # 1000 - 500 = 500 -> 20% off -> 400 (missed thresh 750 -> final 400)
        # SKIP NS -> 1000 -> 20% off -> 800 (>= thresh 750 -> 800 - 600 = 200 OPTIMAL!)
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=1000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "NS-500",
                "name": "500 off",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 500,
                "stackable": False,
                "priority": 10,
            },
            {
                "rule_id": "ST-20",
                "name": "20% off stackable",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 2000,
                "stackable": True,
                "priority": 8,
            },
            {
                "rule_id": "ORD-600",
                "name": "600 off >= 750",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 750,
                "reward": {"kind": "fixed", "amount_minor": 600},
                "stackable": True,
                "priority": 5,
            },
        ]
        res = _opt(cart, rules)
        assert res.optimal_final_total_minor == 200
        assert [a.rule for a in res.quote.trace.applied] == ["ST-20", "ORD-600"]

    def test_greedy_incumbent_preserves_phase_order_when_order_discount_exceeds_unit_discount(
        self,
    ) -> None:
        # Regression: an order-level fixed discount equal to cart subtotal (saving=50)
        # must not be pushed before a smaller unit discount (saving=1) in SearchState,
        # which otherwise leaves rem_subtotal=-1 before the trailing percentage order rule.
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=50,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=0,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "R1",
                "name": "Rule 1",
                "stackable": False,
                "exclusivity_group": None,
                "priority": 0,
                "validity": {"active": True},
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 100,
            },
            {
                "rule_id": "R2",
                "name": "Rule 2",
                "stackable": True,
                "exclusivity_group": None,
                "priority": 0,
                "validity": {"active": True},
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 50},
            },
            {
                "rule_id": "R3",
                "name": "Rule 3",
                "stackable": True,
                "exclusivity_group": None,
                "priority": 0,
                "validity": {"active": True},
                "rule_type": "nth_visit",
                "nth_visit": 1,
                "reward": {"kind": "percentage", "percent_bps": 100},
            },
        ]
        ctx = CustomerContext(customer_id="cust-order-before-unit", monthly_visit_count=1)
        snapshot = parse_rule_set_snapshot({"version": 1, "currency": "USD", "rules": rules})
        index = CompiledRuleIndex.from_snapshot(snapshot)
        gen = generate_candidates(cart, index, ctx, NOW)

        greedy_sel, greedy_pay = compute_greedy_incumbent(cart, gen.candidates)
        assert greedy_pay == 0
        assert [c.rule.rule_id for c in greedy_sel] == ["R1", "R2"]

        res_opt = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=True)
        res_mono = optimize_pricing(cart, index, ctx, NOW, enable_decomposition=False)
        bf = brute_force_solve(cart, gen.candidates, max_candidates=14)

        assert res_opt.optimal_final_total_minor == 0
        assert res_opt.optimal_final_total_minor == res_mono.optimal_final_total_minor == bf.best_payable_minor
        assert (
            tuple(sorted(res_opt.selected_candidates, key=canonical_candidate_sort_key))
            == tuple(sorted(res_mono.selected_candidates, key=canonical_candidate_sort_key))
            == bf.best_candidates
        )
