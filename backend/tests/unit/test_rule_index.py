"""Unit tests for CompiledRuleIndex (in-memory rule indexing and retrieval)."""

from types import MappingProxyType

import pytest

from app.domain.cart import Cart, CartItem
from app.domain.promotions import parse_promotion_rule, parse_rule_set_snapshot
from app.engine.rule_index import CompiledRuleIndex


class TestCompiledRuleIndex:
    """Verify deterministic ordering and selective rule retrieval."""

    def test_rules_sorted_by_priority_desc_then_rule_id_asc(self) -> None:
        snapshot = parse_rule_set_snapshot(
            {
                "version": 1,
                "currency": "USD",
                "rules": [
                    {
                        "rule_id": "R-B",
                        "name": "B",
                        "rule_type": "percentage",
                        "target_scope": "item",
                        "targets": ["shirt"],
                        "percent_bps": 1000,
                        "priority": 5,
                    },
                    {
                        "rule_id": "R-A",
                        "name": "A",
                        "rule_type": "percentage",
                        "target_scope": "item",
                        "targets": ["shirt"],
                        "percent_bps": 1000,
                        "priority": 5,
                    },
                    {
                        "rule_id": "R-HIGH",
                        "name": "High",
                        "rule_type": "percentage",
                        "target_scope": "item",
                        "targets": ["shirt"],
                        "percent_bps": 2000,
                        "priority": 20,
                    },
                ],
            }
        )
        index = CompiledRuleIndex.from_snapshot(snapshot)
        assert [r.rule_id for r in index.rules_ordered] == ["R-HIGH", "R-A", "R-B"]

    def test_500_rule_index_retrieves_only_relevant_rules(self) -> None:
        rules = []
        for i in range(495):
            rules.append(
                {
                    "rule_id": f"IRREL-{i:03d}",
                    "name": f"Irrelevant {i}",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": [f"sku-other-{i}"],
                    "percent_bps": 1000,
                    "priority": 1,
                }
            )
        rules.extend(
            [
                {
                    "rule_id": "HIT-SKU",
                    "name": "Shirt 10%",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 1000,
                    "priority": 10,
                },
                {
                    "rule_id": "HIT-CAT",
                    "name": "Apparel $2",
                    "rule_type": "fixed",
                    "target_scope": "category",
                    "targets": ["apparel"],
                    "amount_minor": 200,
                    "priority": 8,
                },
                {
                    "rule_id": "HIT-BUNDLE",
                    "name": "Combo",
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "category", "target": "apparel", "quantity": 1},
                        {"target_scope": "item", "target": "cap", "quantity": 1},
                    ],
                    "bundle_price_minor": 1500,
                    "priority": 6,
                },
                {
                    "rule_id": "HIT-BXGY",
                    "name": "BXGY",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "category",
                    "buy_targets": ["apparel"],
                    "buy_quantity": 2,
                    "get_scope": "item",
                    "get_targets": ["cap"],
                    "get_quantity": 1,
                    "priority": 5,
                },
                {
                    "rule_id": "HIT-ORDER",
                    "name": "Spend $10",
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": 1000,
                    "reward": {"kind": "fixed", "amount_minor": 100},
                    "priority": 2,
                },
            ]
        )
        snapshot = parse_rule_set_snapshot({"version": 7, "currency": "USD", "rules": rules})
        index = CompiledRuleIndex.from_snapshot(snapshot)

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
        relevant = index.retrieve_relevant_rules(cart)
        assert [r.rule_id for r in relevant] == [
            "HIT-SKU",
            "HIT-CAT",
            "HIT-BUNDLE",
            "HIT-BXGY",
            "HIT-ORDER",
        ]

    def test_empty_cart_retrieves_zero_rules(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "ORD-1",
                "name": "Order",
                "rule_type": "order_spend_threshold",
                "threshold_minor": 0,
                "reward": {"kind": "fixed", "amount_minor": 100},
            }
        )
        snapshot = parse_rule_set_snapshot(
            {"version": 1, "currency": "USD", "rules": [rule.model_dump()]}
        )
        index = CompiledRuleIndex.from_snapshot(snapshot)
        assert index.retrieve_relevant_rules(Cart(currency="USD", items=())) == ()

    def test_compiled_rule_index_mappings_are_deeply_read_only(self) -> None:
        rule = parse_promotion_rule(
            {
                "rule_id": "R-IMMUT",
                "name": "Shirt 10%",
                "rule_type": "percentage",
                "target_scope": "item",
                "targets": ["shirt"],
                "percent_bps": 1000,
            }
        )
        cat_rule = parse_promotion_rule(
            {
                "rule_id": "C-IMMUT",
                "name": "Apparel $1",
                "rule_type": "fixed",
                "target_scope": "category",
                "targets": ["apparel"],
                "amount_minor": 100,
            }
        )
        snapshot = parse_rule_set_snapshot(
            {
                "version": 1,
                "currency": "USD",
                "rules": [rule.model_dump(), cat_rule.model_dump()],
            }
        )
        index = CompiledRuleIndex.from_snapshot(snapshot)

        assert isinstance(index.by_sku, MappingProxyType)
        assert isinstance(index.by_category, MappingProxyType)

        with pytest.raises(TypeError):
            index.by_sku["shirt"] = (999,)  # type: ignore[index]
        with pytest.raises(TypeError):
            del index.by_sku["shirt"]  # type: ignore[attr-defined]
        with pytest.raises(AttributeError):
            index.by_sku.clear()  # type: ignore[attr-defined]

        with pytest.raises(TypeError):
            index.by_category["apparel"] = ()  # type: ignore[index]
        with pytest.raises(TypeError):
            del index.by_category["apparel"]  # type: ignore[attr-defined]
        with pytest.raises(AttributeError):
            index.by_category.clear()  # type: ignore[attr-defined]

        # Caller-retained backing dicts must also be cloned into private MappingProxyType.
        backing_sku = {"shirt": (0,)}
        backing_cat = {"apparel": (1,)}
        direct = CompiledRuleIndex(
            version=1,
            currency="USD",
            rules_ordered=(rule, cat_rule),
            by_sku=backing_sku,
            by_category=backing_cat,
            order_rule_orders=(),
        )
        backing_sku["shirt"] = ()
        backing_sku.clear()
        backing_cat["apparel"] = ()
        backing_cat.clear()
        assert direct.by_sku["shirt"] == (0,)
        assert direct.by_category["apparel"] == (1,)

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
        assert [r.rule_id for r in index.retrieve_relevant_rules(cart)] == [
            "C-IMMUT",
            "R-IMMUT",
        ]
        assert [r.rule_id for r in direct.retrieve_relevant_rules(cart)] == [
            "R-IMMUT",
            "C-IMMUT",
        ]
