"""Unit and integration tests for Phase 2 baseline evaluator and trace generation."""

from datetime import datetime, timezone

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.evaluator import evaluate_baseline, materialize_pricing_result
from app.engine.rule_index import CompiledRuleIndex
from app.financial.refunds import calculate_partial_returns_from_quantities

NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="cust-1")


def _eval(cart: Cart, rules: list[dict], customer: CustomerContext = CTX, **kwargs: int):
    snapshot = parse_rule_set_snapshot(
        {"version": 12, "currency": cart.currency, "rules": rules}
    )
    index = CompiledRuleIndex.from_snapshot(snapshot)
    return evaluate_baseline(cart, index, customer, NOW, **kwargs)


class TestEvaluatorOrderStackingAndTrace:
    """Verify order-level stacking, trace completeness, refunds, and determinism."""

    def test_exclusivity_group_traces_exclusive_with_winner(self) -> None:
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
        res = _eval(
            cart,
            [
                {
                    "rule_id": "P",
                    "name": "10% off",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 1000,
                    "exclusivity_group": "G1",
                },
                {
                    "rule_id": "Q",
                    "name": "15% off",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 1500,
                    "exclusivity_group": "G1",
                },
            ],
        )
        assert res.quote.final_total_minor == 1700
        assert [a.rule for a in res.quote.trace.applied] == ["Q"]
        assert [(r.rule, r.reason) for r in res.quote.trace.rejected] == [
            ("P", "exclusive_with Q")
        ]

    def test_order_threshold_met_before_unit_discount_but_missed_afterward(self) -> None:
        # Cart $50.00; unit promo saves $16.00 -> remaining $34.00 < $40.00 threshold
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
        res = _eval(
            cart,
            [
                {
                    "rule_id": "UNIT-40",
                    "name": "40% off shirts",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 4000,
                },
                {
                    "rule_id": "ORD-40",
                    "name": "$5 off >= $40",
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": 4000,
                    "reward": {"kind": "fixed", "amount_minor": 500},
                    "stackable": True,
                },
            ],
        )
        assert res.quote.total_discount_minor == 1600
        assert res.quote.final_total_minor == 3400
        assert [(r.rule, r.reason) for r in res.quote.trace.rejected] == [
            ("ORD-40", RejectionReason.BELOW_THRESHOLD)
        ]

    def test_order_threshold_exact_boundary_met_after_unit_discount(self) -> None:
        # Cart $50.00; unit promo saves $10.00 -> remaining $40.00 == $40.00 threshold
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
        res = _eval(
            cart,
            [
                {
                    "rule_id": "UNIT-10",
                    "name": "$5 off shirts",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "amount_minor": 500,
                    "priority": 10,
                },
                {
                    "rule_id": "ORD-1",
                    "name": "$5 off >= $40",
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": 4000,
                    "reward": {"kind": "fixed", "amount_minor": 500},
                    "stackable": True,
                    "priority": 5,
                },
                {
                    "rule_id": "ORD-2",
                    "name": "10% off >= $30",
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": 3000,
                    "reward": {"kind": "percentage", "percent_bps": 1000},
                    "stackable": True,
                    "priority": 1,
                },
            ],
        )
        # Remaining after UNIT-10 ($10 off shirts -> $30 shirts + $10 cap = $40)
        # ORD-1 takes $5 -> remaining $35 >= $30
        # ORD-2 takes 10% of $35 = $3.50 (350) -> remaining $31.50 (3150)
        assert res.quote.total_discount_minor == 1850
        assert res.quote.final_total_minor == 3150
        assert [a.rule for a in res.quote.trace.applied] == [
            "UNIT-10",
            "ORD-1",
            "ORD-2",
        ]

        # Partial return conservation across all lines after combined unit + multiple order discounts
        r1 = calculate_partial_returns_from_quantities(res.quote, {"L1": 2})
        r2 = calculate_partial_returns_from_quantities(
            res.quote, {"L2": 1}, prior_returned_quantities={"L1": 2}
        )
        assert r1.total_refund_minor + r2.total_refund_minor == 3150

    def test_zero_payable_units_receive_zero_order_allocation(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="freebie",
                    category="misc",
                    quantity=1,
                    unit_price_minor=0,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=1000,
                ),
                CartItem(
                    line_id="L3",
                    sku="cap",
                    category="accessories",
                    quantity=1,
                    unit_price_minor=1000,
                ),
            ),
        )
        res = _eval(
            cart,
            [
                {
                    "rule_id": "FULL-L2",
                    "name": "100% off shirt",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 10_000,
                },
                {
                    "rule_id": "ORD-500",
                    "name": "$5 off",
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": 0,
                    "reward": {"kind": "fixed", "amount_minor": 500},
                    "stackable": True,
                },
            ],
        )
        l1, l2, l3 = res.quote.lines
        assert l1.total_discount_minor == 0
        assert l2.allocated_order_discount_minor == 0
        assert l3.allocated_order_discount_minor == 500
        assert res.quote.final_total_minor == 500

    def test_trace_completeness_across_indexed_and_unindexed_rules_and_no_worse_total(
        self,
    ) -> None:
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
        res = _eval(
            cart,
            [
                {
                    "rule_id": "R-WIN",
                    "name": "20% off shirt",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 2000,
                },
                {
                    "rule_id": "R-CONFLICT",
                    "name": "10% off shirt",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 1000,
                },
                {
                    "rule_id": "R-INACTIVE",
                    "name": "Inactive",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["other"],
                    "amount_minor": 100,
                    "validity": {"active": False},
                },
                {
                    "rule_id": "R-UNMATCHED",
                    "name": "Other SKU",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["other"],
                    "amount_minor": 100,
                },
                {
                    "rule_id": "R-30D",
                    "name": "Already used",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "amount_minor": 100,
                    "customer_eligibility": {"once_per_30_days": True},
                },
            ],
            customer=CustomerContext(
                customer_id="c1", redeemed_rule_ids_30d=frozenset({"R-30D"})
            ),
        )
        assert [a.rule for a in res.quote.trace.applied] == ["R-WIN"]
        rejected_dict = {r.rule: r.reason for r in res.quote.trace.rejected}
        assert rejected_dict == {
            "R-CONFLICT": RejectionReason.UNIT_CONFLICT,
            "R-INACTIVE": RejectionReason.INACTIVE,
            "R-UNMATCHED": RejectionReason.NO_MATCHING_UNITS,
            "R-30D": RejectionReason.ALREADY_REDEEMED_30D,
        }
        # Phase 2 never emits global WORSE_TOTAL
        assert RejectionReason.WORSE_TOTAL not in rejected_dict.values()

    def test_stackable_sku_discount_distinguishes_equal_price_same_pool_bxgy(
        self,
    ) -> None:
        # Proves why preserving both equal-price same-pool BXGY roles matters!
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
        snapshot = parse_rule_set_snapshot(
            {
                "version": 1,
                "currency": "USD",
                "rules": [
                    {
                        "rule_id": "BXGY",
                        "name": "Buy 1 apparel get 1 free",
                        "rule_type": "buy_x_get_y",
                        "buy_scope": "category",
                        "buy_targets": ["apparel"],
                        "buy_quantity": 1,
                        "get_scope": "category",
                        "get_targets": ["apparel"],
                        "get_quantity": 1,
                    },
                    {
                        "rule_id": "STACK-POLO",
                        "name": "Stackable 50% off polo",
                        "rule_type": "percentage",
                        "target_scope": "item",
                        "targets": ["polo"],
                        "percent_bps": 5000,
                        "stackable": True,
                    },
                ],
            }
        )
        index = CompiledRuleIndex.from_snapshot(snapshot)
        from app.engine.candidate_generator import generate_candidates

        gen = generate_candidates(cart, index, CTX, NOW)
        bxgy_buy_polo = next(
            c
            for c in gen.candidates
            if c.rule.rule_id == "BXGY" and c.reward_unit_indices == (1,)
        )
        bxgy_free_polo = next(
            c
            for c in gen.candidates
            if c.rule.rule_id == "BXGY" and c.reward_unit_indices == (0,)
        )
        stack_polo = next(
            c for c in gen.candidates if c.rule.rule_id == "STACK-POLO"
        )

        # (Buy polo, get tee free) + stackable 50% off polo -> $30 total saving!
        q_opt = materialize_pricing_result(
            cart, index, [bxgy_buy_polo, stack_polo], []
        )
        # (Buy tee, get polo free) + stackable 50% off polo -> only $20 saving!
        q_sub = materialize_pricing_result(
            cart, index, [bxgy_free_polo, stack_polo], []
        )
        assert q_opt.total_discount_minor == 3000
        assert q_sub.total_discount_minor == 2000

    def test_determinism_100_runs_identical_quote_and_trace(self) -> None:
        cart = Cart(
            currency="USD",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=3,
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
                "rule_id": "Y",
                "name": "40% off shirts",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 4000,
            },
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
            },
        ]
        first = _eval(cart, rules)
        for _ in range(100):
            nxt = _eval(cart, rules)
            assert nxt == first
