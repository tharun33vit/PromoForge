"""Unit and adversarial tests for candidate generation, BXGY feasibility, and bundles."""

from datetime import datetime, timezone

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import (
    compute_max_bxgy_applications,
    generate_candidates,
)
from app.engine.rule_index import CompiledRuleIndex

NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="cust-1")


def _generate(cart: Cart, rules: list[dict], **kwargs: int) -> object:
    snapshot = parse_rule_set_snapshot(
        {"version": 1, "currency": cart.currency, "rules": rules}
    )
    index = CompiledRuleIndex.from_snapshot(snapshot)
    return generate_candidates(cart, index, CTX, NOW, **kwargs)


class TestPercentageFixedAndOrderCandidates:
    """Verify unit-level and order-level candidate generation."""

    def test_multi_line_same_sku_generates_distinct_unit_candidates(self) -> None:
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
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=2500,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "Y",
                    "name": "40% off shirts",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 4000,
                },
                {
                    "rule_id": "F",
                    "name": "$30 off apparel",
                    "rule_type": "fixed",
                    "target_scope": "category",
                    "targets": ["apparel"],
                    "amount_minor": 3000,
                },
            ],
        )
        assert res.is_search_space_complete is True
        y_cands = [c for c in res.candidates if c.rule.rule_id == "Y"]
        f_cands = [c for c in res.candidates if c.rule.rule_id == "F"]
        assert [(c.unit_indices, c.saving_minor) for c in y_cands] == [
            ((0,), 800),
            ((1,), 800),
            ((2,), 1000),
        ]
        # Fixed capped per unit at unit_price_minor
        assert [(c.unit_indices, c.saving_minor) for c in f_cands] == [
            ((0,), 2000),
            ((1,), 2000),
            ((2,), 2500),
        ]


class TestBXGYFeasibilityAndTiers:
    """Verify BXGY feasibility proof, overlapping pools, ties, and tier rules."""

    def test_adversarial_partial_overlap_buy_only_cheaper_than_reward_is_accepted(
        self,
    ) -> None:
        # Jacket: 10 (buy only), Shirt: 50 (shared), Cap: 20 (get only)
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="jacket",
                    category="outerwear",
                    quantity=1,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="shared",
                    quantity=1,
                    unit_price_minor=5000,
                ),
                CartItem(
                    line_id="L3",
                    sku="cap",
                    category="headwear",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY-1",
                    "name": "Buy 1 get 1",
                    "currency": "INR",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["jacket", "shirt"],
                    "buy_quantity": 1,
                    "get_scope": "item",
                    "get_targets": ["shirt", "cap"],
                    "get_quantity": 1,
                }
            ],
        )
        # Cheapest reward in get_pool={shirt(5000), cap(2000)} is cap(2000).
        # Both (jacket, cap) and (shirt, cap) must be valid!
        assert res.is_search_space_complete is True
        pairs = {(c.buy_unit_indices, c.reward_unit_indices) for c in res.candidates}
        assert pairs == {((0,), (2,)), ((1,), (2,))}

    def test_buy_2_get_1_partial_overlap_with_cheap_buy_only_accepted(self) -> None:
        # Jacket(10, B_only) + Shirt(50, S) buying Cap(20, G_only) must NOT be rejected
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="jacket",
                    category="b",
                    quantity=1,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="s",
                    quantity=1,
                    unit_price_minor=5000,
                ),
                CartItem(
                    line_id="L3",
                    sku="cap",
                    category="g",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY-21",
                    "name": "Buy 2 get 1",
                    "currency": "INR",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["jacket", "shirt"],
                    "buy_quantity": 2,
                    "get_scope": "item",
                    "get_targets": ["shirt", "cap"],
                    "get_quantity": 1,
                }
            ],
        )
        assert len(res.candidates) == 1
        assert res.candidates[0].buy_unit_indices == (0, 1)
        assert res.candidates[0].reward_unit_indices == (2,)

    def test_shared_pool_unit_cheaper_than_other_reward_cannot_be_bypassed(self) -> None:
        # Jacket: 10 (B_only), Shirt: 15 (S), Cap: 20 (G_only), Buy 1 Get 1.
        # Cheapest in get_pool is Shirt(15), so Cap(20) cannot be rewarded in tier 1.
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="jacket",
                    category="b",
                    quantity=1,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="s",
                    quantity=1,
                    unit_price_minor=1500,
                ),
                CartItem(
                    line_id="L3",
                    sku="cap",
                    category="g",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY",
                    "name": "Buy 1 get 1",
                    "currency": "INR",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["jacket", "shirt"],
                    "buy_quantity": 1,
                    "get_scope": "item",
                    "get_targets": ["shirt", "cap"],
                    "get_quantity": 1,
                }
            ],
        )
        # Only Jacket(10) -> Shirt(15) is valid; Cap(20) cannot be free.
        assert [(c.buy_unit_indices, c.reward_unit_indices) for c in res.candidates] == [
            ((0,), (1,))
        ]

    def test_same_pool_equal_price_preserves_both_mirror_roles(self) -> None:
        # Shirt1 (polo, 2000) and Shirt2 (tee, 2000) in category apparel; Buy 1 Get 1.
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
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY-EQ",
                    "name": "Buy 1 apparel get 1 free",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "category",
                    "buy_targets": ["apparel"],
                    "buy_quantity": 1,
                    "get_scope": "category",
                    "get_targets": ["apparel"],
                    "get_quantity": 1,
                }
            ],
        )
        # Must preserve BOTH (buy=0, get=1) AND (buy=1, get=0)!
        assert {(c.buy_unit_indices, c.reward_unit_indices) for c in res.candidates} == {
            ((0,), (1,)),
            ((1,), (0,)),
        }

    def test_feasibility_counterexample_k_upper_2_but_k_feasible_1(self) -> None:
        # Shirt_1: 10 (S), Shirt_2: 10 (S), Cap_1: 50 (G_only), Cap_2: 50 (G_only), Buy 1 Get 1
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="s",
                    quantity=2,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L2",
                    sku="cap",
                    category="g",
                    quantity=2,
                    unit_price_minor=5000,
                ),
            ),
        )
        # Cardinality upper bound = min(2/1, 4/1, 4/2) = 2,
        # but cheapest-free forces both Shirts as G for m=2, leaving 0 buy units -> K_feasible = 1.
        k = compute_max_bxgy_applications(
            cart.units,
            buy_pool=(0, 1),
            get_pool=(0, 1, 2, 3),
            buy_quantity=1,
            get_quantity=1,
        )
        assert k == 1

    def test_g_only_first_feasibility_does_not_prune_shared_pool_equal_price_rewards(
        self,
    ) -> None:
        # Jacket: 100 (B_only), Shirt1: 10 (S), Shirt2: 10 (S), Cap1: 10 (G_only), Buy 1 Get 1.
        # K_feasible = 2 (witness takes Cap1 + Shirt1, leaving Jacket + Shirt2).
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="jacket",
                    category="b",
                    quantity=1,
                    unit_price_minor=10000,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="s",
                    quantity=2,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L3",
                    sku="cap",
                    category="g",
                    quantity=1,
                    unit_price_minor=1000,
                ),
            ),
        )
        assert (
            compute_max_bxgy_applications(
                cart.units,
                buy_pool=(0, 1, 2),
                get_pool=(1, 2, 3),
                buy_quantity=1,
                get_quantity=1,
            )
            == 2
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY",
                    "name": "B1G1",
                    "currency": "INR",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["jacket", "shirt"],
                    "buy_quantity": 1,
                    "get_scope": "item",
                    "get_targets": ["shirt", "cap"],
                    "get_quantity": 1,
                }
            ],
        )
        tier1_rewards = {
            c.reward_unit_indices for c in res.candidates if c.application_tier == 1
        }
        # All 3 equal-price reward units (Shirt1=1, Shirt2=2, Cap1=3) preserved!
        assert tier1_rewards == {(1,), (2,), (3,)}

    def test_overlapping_tier_cutoff_tie_y2_uses_exact_slot_prices(self) -> None:
        # get_pool: [5, 10#A, 10#B, 20], Y=2, B_only has 2 jackets (100 each) -> K_feasible=2
        cart = Cart(
            currency="INR",
            items=(
                CartItem(
                    line_id="L1",
                    sku="jacket",
                    category="b",
                    quantity=2,
                    unit_price_minor=10000,
                ),
                CartItem(
                    line_id="L2",
                    sku="c5",
                    category="g",
                    quantity=1,
                    unit_price_minor=500,
                ),
                CartItem(
                    line_id="L3",
                    sku="c10",
                    category="g",
                    quantity=2,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L4",
                    sku="c20",
                    category="g",
                    quantity=1,
                    unit_price_minor=2000,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY-Y2",
                    "name": "B1G2",
                    "currency": "INR",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["jacket"],
                    "buy_quantity": 1,
                    "get_scope": "category",
                    "get_targets": ["g"],
                    "get_quantity": 2,
                }
            ],
        )
        t1_rewards = {
            c.reward_unit_indices for c in res.candidates if c.application_tier == 1
        }
        t2_rewards = {
            c.reward_unit_indices for c in res.candidates if c.application_tier == 2
        }
        # Tier 1 slot_prices = (500, 1000) -> {(2, 3), (2, 4)}, NEVER (3, 4)!
        assert t1_rewards == {(2, 3), (2, 4)}
        # Tier 2 slot_prices = (1000, 2000) -> {(3, 5), (4, 5)}
        assert t2_rewards == {(3, 5), (4, 5)}

        t2_reqs = {
            (c.reward_unit_indices, c.required_prior_tiers, c.required_prior_reward_mask)
            for c in res.candidates
            if c.application_tier == 2
        }
        assert ((3, 5), (1,), (1 << 2) | (1 << 4)) in t2_reqs
        assert ((4, 5), (1,), (1 << 2) | (1 << 3)) in t2_reqs


class TestBundleAndCapGeneration:
    """Verify bundle candidate generation, equivalence, and streaming cap behavior."""

    def test_bundle_preserves_multiple_compositions_and_deduplicates_overlapping_roles(
        self,
    ) -> None:
        # burger#0 ($10), burger#1 ($8), drink#2 ($4); bundle = 1 item:burger + 1 cat:food ($10)
        # Actually overlapping: item:burger + cat:apparel where burger is in apparel + drink in apparel?
        # Let's test BOTH: multiple compositions AND overlapping component deduplication!
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=2,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L2",
                    sku="pants",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=1500,
                ),
            ),
        )
        # Bundle: 1 item:shirt + 1 category:apparel for $15
        # Assignments:
        #   shirt#0 + shirt#1 -> (0, 1), gross 2000, saving 500 (reached twice if not deduped!)
        #   shirt#0 + pants#2 -> (0, 2), gross 2500, saving 1000
        #   shirt#1 + pants#2 -> (1, 2), gross 2500, saving 1000
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BND-1",
                    "name": "Outfit",
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "item", "target": "shirt", "quantity": 1},
                        {"target_scope": "category", "target": "apparel", "quantity": 1},
                    ],
                    "bundle_price_minor": 1500,
                }
            ],
        )
        unit_tuples = [c.unit_indices for c in res.candidates]
        # Exactly 3 distinct unit tuples, no duplicate (0, 1), and non-max (0, 1) preserved!
        assert sorted(unit_tuples) == [(0, 1), (0, 2), (1, 2)]
        assert len(unit_tuples) == len(set(unit_tuples))

        # Check exact unit_direct_discounts sum for (0, 2) saving 1000 over [1000, 1500]
        c_02 = next(c for c in res.candidates if c.unit_indices == (0, 2))
        assert c_02.saving_minor == 1000
        assert sum(d for _, d in c_02.unit_direct_discounts) == 1000

    def test_bundle_non_positive_saving_rejected_as_zero_saving(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="a",
                    category="c",
                    quantity=1,
                    unit_price_minor=500,
                ),
                CartItem(
                    line_id="L2",
                    sku="b",
                    category="c",
                    quantity=1,
                    unit_price_minor=500,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BND-BAD",
                    "name": "No saving",
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "item", "target": "a", "quantity": 1},
                        {"target_scope": "item", "target": "b", "quantity": 1},
                    ],
                    "bundle_price_minor": 1000,
                }
            ],
        )
        assert res.candidates == ()
        assert [(r.rule, r.reason) for r in res.rejected_rules] == [
            ("BND-BAD", RejectionReason.ZERO_SAVING)
        ]

    def test_streaming_cap_stops_early_and_marks_incomplete(self) -> None:
        # 30 equal-price units matching Buy 4 Get 2 -> millions of raw combos,
        # streaming cap must stop cleanly at 1024 without hanging or OOM.
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=30,
                    unit_price_minor=1000,
                ),
            ),
        )
        res = _generate(
            cart,
            [
                {
                    "rule_id": "BXGY-BIG",
                    "name": "Buy 4 Get 2",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["shirt"],
                    "buy_quantity": 4,
                    "get_scope": "item",
                    "get_targets": ["shirt"],
                    "get_quantity": 2,
                }
            ],
            max_candidates_per_rule=128,
            max_total_candidates=512,
        )
        assert res.total_candidates_generated == 128
        assert res.is_search_space_complete is False
        assert res.capped_rule_ids == ("BXGY-BIG",)
