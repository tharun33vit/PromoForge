"""Unit tests for rule-level eligibility evaluation."""

from datetime import datetime, timezone

import pytest

from app.core.exceptions import CurrencyMismatchError
from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import RejectionReason
from app.domain.promotions import parse_promotion_rule
from app.engine.eligibility import classify_unindexed_rule, evaluate_rule_eligibility


def _sample_cart(unit_price: int = 2000) -> Cart:
    return Cart(
        currency="USD",
        items=(
            CartItem(
                line_id="L1",
                sku="shirt",
                category="apparel",
                quantity=2,
                unit_price_minor=unit_price,
            ),
        ),
    )


class TestEligibilityEvaluation:
    """Verify active flags, UTC windows, 30d limits, Nth visit, and spend thresholds."""

    def test_inactive_rule_rejected(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R1",
                "name": "Inactive",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 1000,
                "validity": {"active": False},
            }
        )
        verdict = evaluate_rule_eligibility(
            rule,
            _sample_cart(),
            CustomerContext(customer_id="c1"),
            datetime(2026, 8, 10, tzinfo=timezone.utc),
        )
        assert verdict.eligible is False
        assert verdict.rejection_reason == RejectionReason.INACTIVE
        assert (
            classify_unindexed_rule(rule, datetime(2026, 8, 10, tzinfo=timezone.utc))
            == RejectionReason.INACTIVE
        )

    def test_validity_window_inclusive_boundaries(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-WIN",
                "name": "Windowed",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 1000,
                "validity": {
                    "valid_from": "2026-08-01T00:00:00Z",
                    "valid_until": "2026-08-31T23:59:59Z",
                },
            }
        )
        ctx = CustomerContext(customer_id="c1")
        cart = _sample_cart()

        # Exactly on start and end boundaries -> eligible
        assert evaluate_rule_eligibility(
            rule, cart, ctx, datetime(2026, 8, 1, 0, 0, 0, tzinfo=timezone.utc)
        ).eligible
        assert evaluate_rule_eligibility(
            rule, cart, ctx, datetime(2026, 8, 31, 23, 59, 59, tzinfo=timezone.utc)
        ).eligible

        # 1 second before / after -> outside window
        before = evaluate_rule_eligibility(
            rule, cart, ctx, datetime(2026, 7, 31, 23, 59, 59, tzinfo=timezone.utc)
        )
        assert not before.eligible
        assert before.rejection_reason == RejectionReason.OUTSIDE_VALIDITY_WINDOW

        after = evaluate_rule_eligibility(
            rule, cart, ctx, datetime(2026, 9, 1, 0, 0, 0, tzinfo=timezone.utc)
        )
        assert not after.eligible
        assert after.rejection_reason == RejectionReason.OUTSIDE_VALIDITY_WINDOW

    def test_once_per_30_days_rejected_when_already_redeemed(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-30D",
                "name": "Once per 30d",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 2000,
                "customer_eligibility": {"once_per_30_days": True},
            }
        )
        cart = _sample_cart()
        now = datetime(2026, 8, 10, tzinfo=timezone.utc)

        fresh = evaluate_rule_eligibility(
            rule, cart, CustomerContext(customer_id="c1"), now
        )
        assert fresh.eligible

        used = evaluate_rule_eligibility(
            rule,
            cart,
            CustomerContext(
                customer_id="c1", redeemed_rule_ids_30d=frozenset({"R-30D"})
            ),
            now,
        )
        assert not used.eligible
        assert used.rejection_reason == RejectionReason.ALREADY_REDEEMED_30D

    def test_nth_visit_and_customer_visit_eligibility(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-VISIT",
                "name": "3rd visit",
                "rule_type": "nth_visit",
                "nth_visit": 3,
                "reward": {"kind": "fixed", "amount_minor": 500},
            }
        )
        cart = _sample_cart()
        now = datetime(2026, 8, 10, tzinfo=timezone.utc)

        for count in (1, 2, 4):
            v = evaluate_rule_eligibility(
                rule, cart, CustomerContext(customer_id="c1", monthly_visit_count=count), now
            )
            assert not v.eligible
            assert v.rejection_reason == RejectionReason.VISIT_MISMATCH

        assert evaluate_rule_eligibility(
            rule, cart, CustomerContext(customer_id="c1", monthly_visit_count=3), now
        ).eligible

    def test_order_spend_threshold_boundary(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-ORD",
                "name": "Min $40",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 4000,
                "reward": {"kind": "fixed", "amount_minor": 500},
            }
        )
        ctx = CustomerContext(customer_id="c1")
        now = datetime(2026, 8, 10, tzinfo=timezone.utc)

        below = evaluate_rule_eligibility(rule, _sample_cart(unit_price=1999), ctx, now)
        assert not below.eligible
        assert below.rejection_reason == RejectionReason.BELOW_THRESHOLD

        exact = evaluate_rule_eligibility(rule, _sample_cart(unit_price=2000), ctx, now)
        assert exact.eligible

    def test_currency_mismatch_raises(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-INR",
                "name": "INR",
                "currency": "INR",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["shirt"],
                "amount_minor": 100,
            }
        )
        with pytest.raises(CurrencyMismatchError):
            evaluate_rule_eligibility(
                rule,
                _sample_cart(),
                CustomerContext(customer_id="c1"),
                datetime(2026, 8, 10, tzinfo=timezone.utc),
            )
