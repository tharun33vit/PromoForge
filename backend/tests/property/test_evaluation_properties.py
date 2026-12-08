"""Hypothesis property-based tests for Phase 2 evaluation invariants."""

from datetime import datetime, timezone

from hypothesis import given, settings
from hypothesis import strategies as st

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.evaluator import evaluate_baseline
from app.engine.rule_index import CompiledRuleIndex

NOW = datetime(2026, 8, 10, tzinfo=timezone.utc)


@st.composite
def _cart_and_ruleset(draw: st.DrawFn) -> tuple[Cart, list[dict], CustomerContext]:
    skus = ["shirt", "cap", "burger", "drink", "shoe"]
    cats = ["apparel", "accessories", "food"]

    n_lines = draw(st.integers(min_value=1, max_value=8))
    items = tuple(
        CartItem(
            line_id=f"L{i + 1}",
            sku=draw(st.sampled_from(skus)),
            category=draw(st.sampled_from(cats)),
            quantity=draw(st.integers(min_value=1, max_value=3)),
            unit_price_minor=draw(st.integers(min_value=0, max_value=5000)),
        )
        for i in range(n_lines)
    )
    cart = Cart(currency="USD", items=items)

    n_rules = draw(st.integers(min_value=1, max_value=8))
    rules: list[dict] = []
    for idx in range(n_rules):
        kind = draw(
            st.sampled_from(
                [
                    "percentage",
                    "fixed",
                    "buy_x_get_y",
                    "bundle_price",
                    "order_spend_threshold",
                    "nth_visit",
                ]
            )
        )
        stackable = draw(st.booleans())
        excl = draw(st.sampled_from([None, "G1", "G2"]))
        prio = draw(st.integers(min_value=0, max_value=20))
        base = {
            "rule_id": f"R{idx + 1}",
            "name": f"Rule {idx + 1}",
            "stackable": stackable,
            "exclusivity_group": excl,
            "priority": prio,
            "validity": {"active": draw(st.booleans())},
        }
        if kind == "percentage":
            base.update(
                {
                    "rule_type": "percentage",
                    "target_scope": draw(st.sampled_from(["item", "category"])),
                    "targets": [draw(st.sampled_from(skus if True else cats))],
                    "percent_bps": draw(st.integers(min_value=100, max_value=10_000)),
                }
            )
            if base["target_scope"] == "category":
                base["targets"] = [draw(st.sampled_from(cats))]
        elif kind == "fixed":
            scope = draw(st.sampled_from(["item", "category"]))
            base.update(
                {
                    "rule_type": "fixed",
                    "target_scope": scope,
                    "targets": [draw(st.sampled_from(skus if scope == "item" else cats))],
                    "amount_minor": draw(st.integers(min_value=1, max_value=3000)),
                }
            )
        elif kind == "buy_x_get_y":
            base.update(
                {
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": [draw(st.sampled_from(skus))],
                    "buy_quantity": draw(st.integers(min_value=1, max_value=2)),
                    "get_scope": "item",
                    "get_targets": [draw(st.sampled_from(skus))],
                    "get_quantity": 1,
                }
            )
        elif kind == "bundle_price":
            s1, s2 = draw(
                st.lists(st.sampled_from(skus), min_size=2, max_size=2, unique=True)
            )
            base.update(
                {
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "item", "target": s1, "quantity": 1},
                        {"target_scope": "item", "target": s2, "quantity": 1},
                    ],
                    "bundle_price_minor": draw(st.integers(min_value=0, max_value=5000)),
                }
            )
        elif kind == "order_spend_threshold":
            base.update(
                {
                    "rule_type": "order_spend_threshold",
                    "threshold_minor": draw(st.integers(min_value=0, max_value=10_000)),
                    "reward": {
                        "kind": "fixed",
                        "amount_minor": draw(st.integers(min_value=1, max_value=2000)),
                    },
                }
            )
        else:
            base.update(
                {
                    "rule_type": "nth_visit",
                    "nth_visit": draw(st.integers(min_value=1, max_value=4)),
                    "reward": {
                        "kind": "percentage",
                        "percent_bps": draw(st.integers(min_value=100, max_value=5000)),
                    },
                }
            )
        rules.append(base)

    ctx = CustomerContext(
        customer_id="cust-prop",
        monthly_visit_count=draw(st.integers(min_value=1, max_value=4)),
    )
    return cart, rules, ctx


@settings(max_examples=120)
@given(data=_cart_and_ruleset())
def test_evaluation_invariants_conservation_exclusivity_and_determinism(
    data: tuple[Cart, list[dict], CustomerContext],
) -> None:
    """Verify conservation, non-negativity, exclusivity, trace completeness, and determinism."""
    cart, rules, ctx = data
    snapshot = parse_rule_set_snapshot(
        {"version": 1, "currency": cart.currency, "rules": rules}
    )
    index = CompiledRuleIndex.from_snapshot(snapshot)

    res1 = evaluate_baseline(cart, index, ctx, NOW)
    res2 = evaluate_baseline(cart, index, ctx, NOW)
    assert res1 == res2

    q = res1.quote
    # Monetary conservation & bounds
    assert 0 <= q.total_discount_minor <= q.original_total_minor
    assert q.final_total_minor == q.original_total_minor - q.total_discount_minor
    assert q.final_total_minor >= 0
    assert sum(line.total_discount_minor for line in q.lines) == q.total_discount_minor
    assert sum(line.final_minor for line in q.lines) == q.final_total_minor
    for line in q.lines:
        assert line.final_minor >= 0
        for u in line.unit_allocations:
            assert 0 <= u.total_discount_minor <= u.original_minor
            assert u.paid_minor == u.original_minor - u.total_discount_minor

    # Exclusivity group & non-stackable unit invariants
    rule_by_id = {r.rule_id: r for r in snapshot.rules}
    applied_excl_groups: list[str] = []
    non_stackable_units_seen: set[str] = set()
    for app in q.trace.applied:
        rule = rule_by_id[app.rule]
        if rule.exclusivity_group is not None:
            assert rule.exclusivity_group not in applied_excl_groups
            applied_excl_groups.append(rule.exclusivity_group)
        if not rule.stackable:
            # Order-level non-stackable covers whole cart; unit-level covers app.units
            if rule.rule_type in ("order_spend_threshold", "nth_visit"):
                assert not non_stackable_units_seen
                non_stackable_units_seen.update(u.unit_id for u in cart.units)
            else:
                for uid in app.units:
                    assert uid not in non_stackable_units_seen
                    non_stackable_units_seen.add(uid)

    # Trace completeness: every rule in snapshot appears in exactly one of applied or rejected
    applied_ids = {a.rule for a in q.trace.applied}
    rejected_ids = {r.rule for r in q.trace.rejected}
    assert applied_ids.isdisjoint(rejected_ids)
    assert applied_ids | rejected_ids == {r.rule_id for r in snapshot.rules}
    assert RejectionReason.WORSE_TOTAL not in {r.reason for r in q.trace.rejected}
