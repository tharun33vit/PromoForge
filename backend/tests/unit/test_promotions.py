"""Unit tests for discriminated JSON promotion rule schemas and RuleSetSnapshot."""

from datetime import datetime, timezone

import pytest

from app.core.exceptions import RuleValidationError
from app.domain.promotions import (
    BundlePriceRule,
    BuyXGetYRule,
    FixedDiscountRule,
    NthVisitRule,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    parse_promotion_rule,
    parse_rule_set_snapshot,
)


class TestPromotionRuleSchemas:
    """Verify valid and invalid schemas for every Aptos P3 promotion type."""

    def test_valid_percentage_item_rule(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "Y",
                "name": "40% off shirts",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 4000,
                "priority": 10,
                "exclusivity_group": "apparel-pct",
            }
        )
        assert isinstance(rule, PercentageDiscountRule)
        assert rule.percent_bps == 4000
        assert rule.stackable is False

    def test_valid_fixed_category_rule_with_once_per_30_days(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-FIX",
                "name": "$5 off footwear",
                "rule_type": "fixed",
                "target_scope": "category",
                "targets": ["footwear"],
                "amount_minor": 500,
                "customer_eligibility": {"once_per_30_days": True},
            }
        )
        assert isinstance(rule, FixedDiscountRule)
        assert rule.amount_minor == 500
        assert rule.customer_eligibility.once_per_30_days is True

    def test_valid_buy_x_get_y_rule(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "X",
                "name": "Buy 2 shirts get 1 cap free",
                "rule_type": "buy_x_get_y",
                "buy_scope": "item",
                "buy_targets": ["shirt"],
                "buy_quantity": 2,
                "get_scope": "item",
                "get_targets": ["cap"],
                "get_quantity": 1,
            }
        )
        assert isinstance(rule, BuyXGetYRule)
        assert rule.buy_quantity == 2
        assert rule.get_quantity == 1

    def test_valid_bundle_price_rule(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "B-1",
                "name": "Meal Combo",
                "rule_type": "bundle_price",
                "components": [
                    {"target_scope": "item", "target": "burger", "quantity": 1},
                    {"target_scope": "category", "target": "drinks", "quantity": 1},
                ],
                "bundle_price_minor": 1200,
            }
        )
        assert isinstance(rule, BundlePriceRule)
        assert rule.bundle_price_minor == 1200
        assert len(rule.components) == 2

    def test_valid_order_spend_threshold_rule(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "ORD-10",
                "name": "$10 off orders >= $50",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 5000,
                "reward": {"kind": "fixed", "amount_minor": 1000},
            }
        )
        assert isinstance(rule, OrderSpendThresholdRule)
        assert rule.threshold_minor == 5000
        assert rule.reward.kind == "fixed"

    def test_valid_nth_visit_rule_with_validity_window(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "VISIT-5",
                "name": "15% off 5th visit in month",
                "rule_type": "nth_visit",
                "nth_visit": 5,
                "reward": {"kind": "percentage", "percent_bps": 1500},
                "validity": {
                    "active": True,
                    "valid_from": "2026-08-01T00:00:00Z",
                    "valid_until": "2026-08-31T23:59:59Z",
                },
            }
        )
        assert isinstance(rule, NthVisitRule)
        assert rule.nth_visit == 5
        assert rule.validity.valid_from == datetime(2026, 8, 1, 0, 0, tzinfo=timezone.utc)

    @pytest.mark.parametrize(
        "bad_payload",
        [
            # Unknown rule type
            {"rule_id": "R1", "name": "Bad", "rule_type": "unknown"},
            # Percentage out of range or float or bool
            {
                "rule_id": "R1",
                "name": "Bad pct",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 10001,
            },
            {
                "rule_id": "R1",
                "name": "Bool pct",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": True,
            },
            # Empty targets
            {
                "rule_id": "R1",
                "name": "No targets",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": [],
                "amount_minor": 100,
            },
            # Duplicate targets
            {
                "rule_id": "R1",
                "name": "Dup targets",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["a", "a"],
                "amount_minor": 100,
            },
            # Zero fixed discount
            {
                "rule_id": "R1",
                "name": "Zero fixed",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["a"],
                "amount_minor": 0,
            },
            # Empty bundle components
            {
                "rule_id": "R1",
                "name": "Empty bundle",
                "rule_type": "bundle_price",
                "components": [],
                "bundle_price_minor": 500,
            },
            # Inverted validity window
            {
                "rule_id": "R1",
                "name": "Bad dates",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 1000,
                "reward": {"kind": "fixed", "amount_minor": 100},
                "validity": {
                    "valid_from": "2026-09-01T00:00:00Z",
                    "valid_until": "2026-08-01T00:00:00Z",
                },
            },
            # Conflicting nth_visit values
            {
                "rule_id": "R1",
                "name": "Conflict visit",
                "rule_type": "nth_visit",
                "nth_visit": 3,
                "reward": {"kind": "fixed", "amount_minor": 100},
                "customer_eligibility": {"nth_visit_in_month": 4},
            },
        ],
    )
    def test_invalid_promotion_rules_rejected(self, bad_payload: dict) -> None:
        with pytest.raises(RuleValidationError):
            parse_promotion_rule(bad_payload)

    def test_rule_set_snapshot_validation_rejects_duplicates_and_currency_mismatch(
        self,
    ) -> None:
        valid = parse_rule_set_snapshot(
            {
                "version": 12,
                "currency": "USD",
                "rules": [
                    {
                        "rule_id": "Y",
                        "name": "40% off shirts",
                        "rule_type": "percentage",
                        "target_scope": "item",
                        "targets": ["shirt"],
                        "percent_bps": 4000,
                    }
                ],
            }
        )
        assert valid.version == 12
        assert len(valid.rules) == 1

        # Duplicate rule_id
        with pytest.raises(RuleValidationError):
            parse_rule_set_snapshot(
                {
                    "version": 1,
                    "currency": "USD",
                    "rules": [
                        {
                            "rule_id": "R1",
                            "name": "A",
                            "rule_type": "fixed",
                            "target_scope": "item",
                            "targets": ["x"],
                            "amount_minor": 100,
                        },
                        {
                            "rule_id": "R1",
                            "name": "B",
                            "rule_type": "fixed",
                            "target_scope": "item",
                            "targets": ["y"],
                            "amount_minor": 100,
                        },
                    ],
                }
            )

        # Currency mismatch
        with pytest.raises(RuleValidationError):
            parse_rule_set_snapshot(
                {
                    "version": 1,
                    "currency": "USD",
                    "rules": [
                        {
                            "rule_id": "R1",
                            "name": "INR rule",
                            "currency": "INR",
                            "rule_type": "fixed",
                            "target_scope": "item",
                            "targets": ["x"],
                            "amount_minor": 100,
                        }
                    ],
                }
            )
