"""Unit tests for compatibility truth table, BXGY tier dependencies, and equivalence."""

from datetime import datetime, timezone
from itertools import combinations

import pytest

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import (
    PromotionCandidate,
    compute_max_bxgy_applications,
    generate_candidates,
)
from app.engine.compatibility import (
    can_add_candidate,
    check_pairwise_compatibility,
    is_valid_candidate_set,
)
from app.engine.rule_index import CompiledRuleIndex

NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="c1")


def _build_candidates(
    cart: Cart, rules: list[dict]
) -> dict[str, list[PromotionCandidate]]:
    snapshot = parse_rule_set_snapshot(
        {"version": 1, "currency": cart.currency, "rules": rules}
    )
    index = CompiledRuleIndex.from_snapshot(snapshot)
    res = generate_candidates(cart, index, CTX, NOW)
    grouped: dict[str, list[PromotionCandidate]] = {}
    for cand in res.candidates:
        grouped.setdefault(cand.rule.rule_id, []).append(cand)
    return grouped


class TestStackingTruthTable:
    """Verify every row of the unit & order-level stacking compatibility truth table."""

    def test_unit_and_order_stacking_matrix(self) -> None:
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
            ),
        )
        rules = [
            {
                "rule_id": "U-NS-1",
                "name": "Non-stack unit 1",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 1000,
                "stackable": False,
            },
            {
                "rule_id": "U-NS-2",
                "name": "Non-stack unit 2",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 200,
                "stackable": False,
            },
            {
                "rule_id": "U-ST-1",
                "name": "Stack unit 1",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 100,
                "stackable": True,
            },
            {
                "rule_id": "U-ST-2",
                "name": "Stack unit 2",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 500,
                "stackable": True,
            },
            {
                "rule_id": "O-NS-1",
                "name": "Non-stack order 1",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 300},
                "stackable": False,
            },
            {
                "rule_id": "O-NS-2",
                "name": "Non-stack order 2",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 400},
                "stackable": False,
            },
            {
                "rule_id": "O-ST-1",
                "name": "Stack order 1",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 150},
                "stackable": True,
                "exclusivity_group": "G-ORD",
            },
            {
                "rule_id": "O-ST-2",
                "name": "Stack order 2",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 250},
                "stackable": True,
            },
            {
                "rule_id": "U-EXCL",
                "name": "Unit in G-ORD",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 50,
                "stackable": True,
                "exclusivity_group": "G-ORD",
            },
        ]
        by_rule = _build_candidates(cart, rules)

        u_ns1_0, u_ns1_1 = by_rule["U-NS-1"][0], by_rule["U-NS-1"][1]
        u_ns2_0 = by_rule["U-NS-2"][0]
        u_st1_0 = by_rule["U-ST-1"][0]
        u_st2_0 = by_rule["U-ST-2"][0]
        o_ns1 = by_rule["O-NS-1"][0]
        o_ns2 = by_rule["O-NS-2"][0]
        o_st1 = by_rule["O-ST-1"][0]
        o_st2 = by_rule["O-ST-2"][0]
        u_excl_1 = by_rule["U-EXCL"][1]

        # Non-stackable + Non-stackable same unit -> Incompatible
        assert check_pairwise_compatibility(u_ns1_0, u_ns2_0).compatible is False
        # Non-stackable + Non-stackable disjoint units -> Compatible
        assert check_pairwise_compatibility(u_ns1_1, u_ns2_0).compatible is True
        # Same rule disjoint units -> Compatible; same unit -> Incompatible
        assert check_pairwise_compatibility(u_ns1_0, u_ns1_1).compatible is True
        assert check_pairwise_compatibility(u_ns1_0, u_ns1_0).compatible is False
        # Stackable + Non-stackable same unit -> Compatible
        assert check_pairwise_compatibility(u_ns1_0, u_st1_0).compatible is True
        # Stackable + Stackable same unit -> Compatible
        assert check_pairwise_compatibility(u_st1_0, u_st2_0).compatible is True
        # Non-stackable order + Non-stackable order -> Incompatible
        assert check_pairwise_compatibility(o_ns1, o_ns2).compatible is False
        # Non-stackable order + Stackable order -> Compatible
        assert check_pairwise_compatibility(o_ns1, o_st1).compatible is True
        # Stackable order + Stackable order -> Compatible
        assert check_pairwise_compatibility(o_st1, o_st2).compatible is True
        # Non-stackable order + Non-stackable unit -> Incompatible
        assert check_pairwise_compatibility(o_ns1, u_ns1_0).compatible is False
        # Non-stackable order + Stackable unit -> Compatible
        assert check_pairwise_compatibility(o_ns1, u_st1_0).compatible is True
        # Stackable order + Non-stackable unit -> Compatible
        assert check_pairwise_compatibility(o_st2, u_ns1_0).compatible is True
        # Same exclusivity group (order + unit, disjoint/stackable) -> Incompatible
        verdict = check_pairwise_compatibility(o_st1, u_excl_1)
        assert verdict.compatible is False
        assert verdict.reason == "exclusive_with O-ST-1"


class TestBXGYTierDependenciesAndEquivalence:
    """Verify explicit tier dependencies and feasibility-vs-candidate equivalence."""

    def test_tier_prerequisites_prevent_skipping_tiers_even_on_equal_prices(self) -> None:
        # Distinct prices [10, 20, 30, 40]
        cart_distinct = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="B",
                    sku="jacket",
                    category="b",
                    quantity=4,
                    unit_price_minor=10000,
                ),
                CartItem(
                    line_id="G1",
                    sku="c10",
                    category="g",
                    quantity=1,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="G2",
                    sku="c20",
                    category="g",
                    quantity=1,
                    unit_price_minor=2000,
                ),
                CartItem(
                    line_id="G3",
                    sku="c30",
                    category="g",
                    quantity=1,
                    unit_price_minor=3000,
                ),
                CartItem(
                    line_id="G4",
                    sku="c40",
                    category="g",
                    quantity=1,
                    unit_price_minor=4000,
                ),
            ),
        )
        rules = [
            {
                "rule_id": "BXGY",
                "name": "B1G1",
                "currency": "INR",
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": ["jacket"],
                "buy_quantity": 1,
                "get_scope": "category",
                "get_targets": ["g"],
                "get_quantity": 1,
            },
            {
                "rule_id": "ALT",
                "name": "50% off c10",
                "currency": "INR",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["c10"],
                "percent_bps": 5000,
            },
        ]
        by_rule = _build_candidates(cart_distinct, rules)
        t1 = next(c for c in by_rule["BXGY"] if c.application_tier == 1)
        t2 = next(
            c
            for c in by_rule["BXGY"]
            if c.application_tier == 2 and c.buy_unit_indices == (1,)
        )
        t3 = next(
            c
            for c in by_rule["BXGY"]
            if c.application_tier == 3 and c.buy_unit_indices == (2,)
        )
        alt_c10 = by_rule["ALT"][0]

        # Tier 2 alone is invalid
        assert is_valid_candidate_set([t2]) is False
        assert can_add_candidate([], t2).compatible is False
        # External promo ALT claiming c10 cannot satisfy Tier 2's prior reward requirement!
        assert is_valid_candidate_set([alt_c10, t2]) is False
        # Skipping tier 2 (Tier 1 + Tier 3) is invalid
        assert is_valid_candidate_set([t1, t3]) is False
        # Contiguous Tier 1 + Tier 2 valid regardless of list order
        assert is_valid_candidate_set([t1, t2]) is True
        assert is_valid_candidate_set([t2, t1]) is True

        # Equal-price ties: [10#A, 10#B, 20, 30]
        cart_equal = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="B",
                    sku="jacket",
                    category="b",
                    quantity=4,
                    unit_price_minor=10000,
                ),
                CartItem(
                    line_id="G1",
                    sku="c10",
                    category="g",
                    quantity=2,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="G2",
                    sku="c20",
                    category="g",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        eq_cands = _build_candidates(cart_equal, [rules[0]])["BXGY"]
        t1_a = next(
            c
            for c in eq_cands
            if c.application_tier == 1
            and c.reward_unit_indices == (4,)
            and c.buy_unit_indices == (0,)
        )
        t1_b = next(
            c
            for c in eq_cands
            if c.application_tier == 1
            and c.reward_unit_indices == (5,)
            and c.buy_unit_indices == (0,)
        )
        t2_a = next(
            c
            for c in eq_cands
            if c.application_tier == 2
            and c.reward_unit_indices == (4,)
            and c.buy_unit_indices == (1,)
        )
        t2_b = next(
            c
            for c in eq_cands
            if c.application_tier == 2
            and c.reward_unit_indices == (5,)
            and c.buy_unit_indices == (1,)
        )

        # Tier-2 equal-price candidate cannot be selected without Tier 1 even though
        # required_prior_reward_mask == 0!
        assert t2_a.required_prior_reward_mask == 0
        assert is_valid_candidate_set([t2_a]) is False
        # Both legitimate equal-price pairings are valid!
        assert is_valid_candidate_set([t1_a, t2_b]) is True
        assert is_valid_candidate_set([t1_b, t2_a]) is True
        # Same unit cannot be used twice
        assert is_valid_candidate_set([t1_a, t2_a]) is False

    @pytest.mark.parametrize(
        "items_spec,buy_targets,get_targets,x,y",
        [
            # Identical pool equal prices
            ([("s", "s", 4, 1000)], ["s"], ["s"], 1, 1),
            # Disjoint pools distinct prices
            (
                [("b", "b", 3, 2000), ("g1", "g", 1, 500), ("g2", "g", 1, 1500)],
                ["b"],
                ["g"],
                1,
                1,
            ),
            # Partial overlap counterexample (K_upper=2, K_feasible=1)
            ([("s", "s", 2, 1000), ("c", "g", 2, 5000)], ["s"], ["s", "c"], 1, 1),
            # Partial overlap with G_only tie-break (K_feasible=2)
            (
                [("j", "b", 1, 5000), ("s", "s", 2, 1000), ("c", "g", 1, 1000)],
                ["j", "s"],
                ["s", "c"],
                1,
                1,
            ),
            # Y=2 with equal-price cutoff tie
            (
                [
                    ("j", "b", 2, 5000),
                    ("g1", "g", 1, 500),
                    ("g2", "g", 2, 1000),
                    ("g3", "g", 1, 2000),
                ],
                ["j"],
                ["g"],
                1,
                2,
            ),
        ],
    )
    def test_bxgy_feasibility_equals_max_valid_candidate_subset_size(
        self,
        items_spec: list[tuple[str, str, int, int]],
        buy_targets: list[str],
        get_targets: list[str],
        x: int,
        y: int,
    ) -> None:
        cart = Cart(
            currency="USD",
            items=tuple(
                CartItem(
                    line_id=f"L{idx + 1}",
                    sku=sku,
                    category=cat,
                    quantity=qty,
                    unit_price_minor=price,
                )
                for idx, (sku, cat, qty, price) in enumerate(items_spec)
            ),
        )
        buy_pool = tuple(u.unit_index for u in cart.units if u.sku in buy_targets)
        get_pool = tuple(
            u.unit_index
            for u in cart.units
            if u.sku in get_targets or u.category in get_targets
        )
        k_feasible = compute_max_bxgy_applications(
            cart.units, buy_pool, get_pool, x, y
        )
        rule = {
            "rule_id": "BXGY",
            "name": "Test BXGY",
            "rule_type": "buy_x_get_y",
            "buy_scope": "item",
            "buy_targets": buy_targets,
            "buy_quantity": x,
            "get_scope": "category" if "g" in get_targets else "item",
            "get_targets": get_targets,
            "get_quantity": y,
        }
        cands = _build_candidates(cart, [rule]).get("BXGY", [])

        # Must exist a valid subset of size k_feasible
        found_k = any(
            is_valid_candidate_set(subset) for subset in combinations(cands, k_feasible)
        )
        assert found_k is True

        # Must NOT exist any valid subset of size k_feasible + 1
        found_k_plus_1 = any(
            is_valid_candidate_set(subset)
            for subset in combinations(cands, k_feasible + 1)
        )
        assert found_k_plus_1 is False
