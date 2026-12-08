"""In-memory compiled rule index for non-blocking rule retrieval (Aptos P3-REQ-17)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from app.domain.cart import Cart
from app.domain.promotions import (
    BundlePriceRule,
    BuyXGetYRule,
    FixedDiscountRule,
    NthVisitRule,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    PromotionRule,
    RuleSetSnapshot,
)


@dataclass(frozen=True, slots=True)
class CompiledRuleIndex:
    """Immutable in-memory index compiled once per RuleSetSnapshot.

    Rules are ordered deterministically by ``(-priority, rule_id)`` so all
    downstream evaluation and tie-breaking uses a canonical rule index.
    """

    version: int
    currency: str
    rules_ordered: tuple[PromotionRule, ...]
    by_sku: Mapping[str, tuple[int, ...]]
    by_category: Mapping[str, tuple[int, ...]]
    order_rule_orders: tuple[int, ...]

    def __post_init__(self) -> None:
        # Copy before wrapping in MappingProxyType so callers retain no mutable backing dict.
        if not isinstance(self.by_sku, MappingProxyType):
            object.__setattr__(self, "by_sku", MappingProxyType(dict(self.by_sku)))
        if not isinstance(self.by_category, MappingProxyType):
            object.__setattr__(
                self, "by_category", MappingProxyType(dict(self.by_category))
            )

    @classmethod
    def from_snapshot(cls, snapshot: RuleSetSnapshot) -> CompiledRuleIndex:
        """Compile a RuleSetSnapshot into inverted SKU/category/order buckets."""
        ordered = tuple(
            sorted(snapshot.rules, key=lambda r: (-r.priority, r.rule_id))
        )
        sku_buckets: dict[str, list[int]] = defaultdict(list)
        cat_buckets: dict[str, list[int]] = defaultdict(list)
        order_rules: list[int] = []

        for rule_order, rule in enumerate(ordered):
            if isinstance(rule, (PercentageDiscountRule, FixedDiscountRule)):
                bucket = sku_buckets if rule.target_scope == "item" else cat_buckets
                for target in rule.targets:
                    bucket[target].append(rule_order)
            elif isinstance(rule, BuyXGetYRule):
                # Index on the more selective required pool (preferring item over category).
                # Both pools are required for a match, so absent anchor implies 0 matches.
                if rule.get_scope == "item" and rule.buy_scope != "item":
                    scope, targets = rule.get_scope, rule.get_targets
                else:
                    scope, targets = rule.buy_scope, rule.buy_targets
                bucket = sku_buckets if scope == "item" else cat_buckets
                for target in targets:
                    bucket[target].append(rule_order)
            elif isinstance(rule, BundlePriceRule):
                # All components are required; anchor on the most selective component.
                sorted_components = sorted(
                    rule.components,
                    key=lambda c: (0 if c.target_scope == "item" else 1, c.target),
                )
                anchor = sorted_components[0]
                bucket = sku_buckets if anchor.target_scope == "item" else cat_buckets
                bucket[anchor.target].append(rule_order)
            elif isinstance(rule, (OrderSpendThresholdRule, NthVisitRule)):
                order_rules.append(rule_order)

        return cls(
            version=snapshot.version,
            currency=snapshot.currency,
            rules_ordered=ordered,
            by_sku=MappingProxyType({k: tuple(v) for k, v in sku_buckets.items()}),
            by_category=MappingProxyType(
                {k: tuple(v) for k, v in cat_buckets.items()}
            ),
            order_rule_orders=tuple(order_rules),
        )

    def retrieve_relevant_rule_orders(self, cart: Cart) -> tuple[int, ...]:
        """Return deterministically sorted rule_order indices relevant to ``cart``."""
        if cart.total_units == 0:
            return ()

        matched: set[int] = set(self.order_rule_orders)
        seen_skus: set[str] = set()
        seen_categories: set[str] = set()

        for item in cart.items:
            if item.sku not in seen_skus:
                seen_skus.add(item.sku)
                matched.update(self.by_sku.get(item.sku, ()))
            if item.category not in seen_categories:
                seen_categories.add(item.category)
                matched.update(self.by_category.get(item.category, ()))

        return tuple(sorted(matched))

    def retrieve_relevant_rules(self, cart: Cart) -> tuple[PromotionRule, ...]:
        """Return PromotionRule objects relevant to ``cart`` in canonical order."""
        return tuple(
            self.rules_ordered[idx]
            for idx in self.retrieve_relevant_rule_orders(cart)
        )
