"""Unit and exhaustive admissibility tests for search_state and lower_bound."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import PromotionCandidate, generate_candidates
from app.engine.lower_bound import (
    compute_lower_bound_breakdown,
    compute_subtree_lower_bound,
)
from app.engine.rule_index import CompiledRuleIndex
from app.engine.search_state import (
    DecisionGroup,
    SearchState,
    build_decision_groups,
    compute_score_key,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.reference_solver.brute_force import (  # noqa: E402
    compute_score_key as bf_score_key,
    evaluate_subset_payable,
    is_independent_valid_subset,
)

NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="cust-lb")


def _build(cart: Cart, rules: list[dict]) -> tuple[Cart, tuple[DecisionGroup, ...], tuple[PromotionCandidate, ...]]:
    snap = parse_rule_set_snapshot({"version": 1, "currency": cart.currency, "rules": rules})
    idx = CompiledRuleIndex.from_snapshot(snap)
    gen = generate_candidates(cart, idx, CTX, NOW)
    groups = build_decision_groups(gen.candidates)
    return cart, groups, gen.candidates


class TestLowerBoundFormulas:
    """Verify exact lower-bound math on worked examples and structural invariants."""

    def test_g39_overlapping_bundles_and_units_exact_root_lb_2700(self) -> None:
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
                "bundle_price_minor": 1300,  # saving 700 (350+350)
                "priority": 10,
                "stackable": False,
            },
            {
                "rule_id": "B1",
                "name": "B1",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "s1", "quantity": 1},
                    {"target_scope": "item", "target": "s2", "quantity": 1},
                ],
                "bundle_price_minor": 1400,  # saving 600 (300+300)
                "priority": 8,
                "stackable": False,
            },
            {
                "rule_id": "B3",
                "name": "B3",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "s3", "quantity": 1},
                    {"target_scope": "item", "target": "s4", "quantity": 1},
                ],
                "bundle_price_minor": 1400,  # saving 600 (300+300)
                "priority": 8,
                "stackable": False,
            },
            {
                "rule_id": "U1",
                "name": "U1",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["s1"],
                "amount_minor": 100,
                "priority": 5,
                "stackable": False,
            },
            {
                "rule_id": "U4",
                "name": "U4",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["s4"],
                "amount_minor": 100,
                "priority": 5,
                "stackable": False,
            },
        ]
        cart, groups, _ = _build(cart, rules)
        state = SearchState.from_cart(cart)
        bd = compute_lower_bound_breakdown(state, groups, 0)
        # Per-unit ns_cap = [300, 350, 350, 300] -> sum 1300; 4000 - 1300 = 2700
        assert bd.rem_subtotal_minor == 4000
        assert bd.ub_units_with_ns_minor == 1300
        assert bd.lower_bound_minor == 2700

    def test_case1_vs_case2_ns_order_vs_ns_unit_tradeoff(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s1", category="c", quantity=1, unit_price_minor=2000),
            ),
        )
        rules = [
            {
                "rule_id": "NS-UNIT",
                "name": "NS Unit 500",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["s1"],
                "amount_minor": 500,
                "stackable": False,
            },
            {
                "rule_id": "ST-UNIT",
                "name": "ST Unit 200",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["s1"],
                "amount_minor": 200,
                "stackable": True,
            },
            {
                "rule_id": "NS-ORD",
                "name": "NS Order 800",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 800},
                "stackable": False,
            },
            {
                "rule_id": "ST-ORD",
                "name": "ST Order 100",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 100},
                "stackable": True,
            },
        ]
        cart, groups, cands = _build(cart, rules)
        state = SearchState.from_cart(cart)
        bd_root = compute_lower_bound_breakdown(state, groups, 0)
        # Case 1 = (500 + 200) + 100 = 800
        # Case 2 = 200 + 800 + 100 = 1100
        assert bd_root.ub_units_with_ns_minor == 700
        assert bd_root.ub_units_st_only_minor == 200
        assert bd_root.max_ns_order_minor == 800
        assert bd_root.ub_stackable_order_minor == 100
        assert bd_root.ub_extension_minor == 1100
        assert bd_root.lower_bound_minor == 900

        # Once NS-UNIT is pushed, Case 2 (NS-ORD) is disabled cleanly
        ns_unit = next(c for c in cands if c.rule.rule_id == "NS-UNIT")
        assert state.try_push(ns_unit) is True
        bd_after = compute_lower_bound_breakdown(state, groups, 1)
        assert bd_after.max_ns_order_minor == 0
        assert bd_after.lower_bound_minor == 1200  # 1500 - (200 + 100)
        state.pop()
        assert state.rem_subtotal == 2000

    def test_stackable_order_exclusivity_group_takes_max_not_sum(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="s1", category="c", quantity=1, unit_price_minor=2000),
            ),
        )
        rules = [
            {
                "rule_id": "O1",
                "name": "O1",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 300},
                "exclusivity_group": "G-ORD",
                "stackable": True,
            },
            {
                "rule_id": "O2",
                "name": "O2",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 600},
                "exclusivity_group": "G-ORD",
                "stackable": True,
            },
            {
                "rule_id": "O3",
                "name": "O3",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 2500,  # Above rem_subtotal -> excluded
                "reward": {"kind": "fixed", "amount_minor": 900},
                "stackable": True,
            },
        ]
        cart, groups, _ = _build(cart, rules)
        bd = compute_lower_bound_breakdown(SearchState.from_cart(cart), groups, 0)
        assert bd.ub_stackable_order_minor == 600
        assert bd.lower_bound_minor == 1400

    def test_exhaustive_dfs_node_admissibility_against_all_valid_completions(self) -> None:
        """Visit every reachable DFS search node on a mixed-rule cart and assert LB(N) <= Payable(S)."""
        cart = Cart(
            currency="USD",
            items=(
                CartItem(line_id="L1", sku="polo", category="apparel", quantity=1, unit_price_minor=2000),
                CartItem(line_id="L2", sku="tee", category="apparel", quantity=1, unit_price_minor=2000),
                CartItem(line_id="L3", sku="cap", category="acc", quantity=1, unit_price_minor=1500),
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
                "rule_id": "BND",
                "name": "Polo+Cap bundle",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "polo", "quantity": 1},
                    {"target_scope": "item", "target": "cap", "quantity": 1},
                ],
                "bundle_price_minor": 2400,  # saves 1100
                "priority": 9,
                "stackable": False,
            },
            {
                "rule_id": "ST-POLO",
                "name": "50% off polo",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["polo"],
                "percent_bps": 5000,
                "priority": 8,
                "stackable": True,
            },
            {
                "rule_id": "ST-APP",
                "name": "$2 off apparel",
                "rule_type": "fixed",
                "target_scope": "category",
                "targets": ["apparel"],
                "amount_minor": 200,
                "priority": 5,
                "stackable": True,
            },
            {
                "rule_id": "ORD-TH",
                "name": "$4 off >= $25",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 2500,
                "reward": {"kind": "fixed", "amount_minor": 400},
                "priority": 4,
                "stackable": True,
            },
            {
                "rule_id": "ORD-NS",
                "name": "30% off order NS",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "percentage", "percent_bps": 3000},
                "priority": 3,
                "stackable": False,
            },
        ]
        cart, groups, cands = _build(cart, rules)
        assert len(cands) <= 14

        # Precompute all valid evaluated subsets using independent oracle
        all_valid: list[tuple[frozenset[str], int]] = []
        for mask in range(1 << len(cands)):
            sub = [cands[i] for i in range(len(cands)) if mask & (1 << i)]
            if not is_independent_valid_subset(sub):
                continue
            payable = evaluate_subset_payable(cart, sub)
            if payable is not None:
                all_valid.append((frozenset(c.candidate_id for c in sub), payable))

        state = SearchState.from_cart(cart)
        checked_nodes = 0

        def dfs(group_idx: int) -> None:
            nonlocal checked_nodes
            lb = compute_subtree_lower_bound(state, groups, group_idx)
            checked_nodes += 1

            prefix_ids = frozenset(c.candidate_id for c in state.selected)
            future_ids = {c.candidate_id for g in groups[group_idx:] for c in g.options}
            completions = [
                payable
                for s_ids, payable in all_valid
                if prefix_ids.issubset(s_ids) and (s_ids - prefix_ids).issubset(future_ids)
            ]
            for comp_payable in completions:
                assert lb <= comp_payable, (
                    f"Inadmissible LB={lb} > Payable={comp_payable} at group={group_idx}, selected={prefix_ids}"
                )

            if group_idx >= len(groups):
                assert bf_score_key(state.rem_subtotal, state.selected) == compute_score_key(
                    state.rem_subtotal, state.selected
                )
                return

            grp = groups[group_idx]
            for opt in grp.options:
                if state.try_push(opt):
                    dfs(group_idx + 1)
                    state.pop()
            dfs(group_idx + 1)

        dfs(0)
        assert checked_nodes > 50
