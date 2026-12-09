"""1,000-run deterministic pricing verification with equal-total tie-breaks & order allocations.

Run from repository root:
    backend\\.venv\\Scripts\\python.exe harness\\invariants\\determinism_1000.py
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.domain.cart import Cart, CartItem, CustomerContext  # noqa: E402
from app.domain.promotions import parse_rule_set_snapshot  # noqa: E402
from app.engine.optimizer import optimize_pricing  # noqa: E402
from app.engine.rule_index import CompiledRuleIndex  # noqa: E402

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
CTX = CustomerContext(customer_id="det-cust-1", monthly_visit_count=2)


def main(runs: int = 1000) -> None:
    cart = Cart(
        currency="USD",
        items=(
            CartItem(line_id="L1", sku="shirt", category="apparel", quantity=2, unit_price_minor=1000),
            CartItem(line_id="L2", sku="cap", category="accessories", quantity=1, unit_price_minor=1000),
            CartItem(line_id="L3", sku="mug", category="home", quantity=1, unit_price_minor=1000),
        ),
    )
    # Deliberate equal-saving exclusivity tie (P-BETA prio 10 vs P-ALPHA prio 10, both save 500)
    # plus stackable order discount spread via largest-remainder across lines/units.
    rules = [
        {
            "rule_id": "P-BETA",
            "name": "Tie B $2.50 off shirt",
            "rule_type": "fixed",
            "target_scope": "item",
            "targets": ["shirt"],
            "amount_minor": 250,
            "priority": 10,
            "exclusivity_group": "tie-grp",
            "stackable": False,
        },
        {
            "rule_id": "P-ALPHA",
            "name": "Tie A 25% off shirt",
            "rule_type": "percentage",
            "target_scope": "item",
            "targets": ["shirt"],
            "percent_bps": 2500,
            "priority": 10,
            "exclusivity_group": "tie-grp",
            "stackable": False,
        },
        {
            "rule_id": "ORD-1000",
            "name": "$10 off order over $20",
            "rule_type": "order_spend_threshold",
            "threshold_minor": 2000,
            "reward": {"kind": "fixed", "amount_minor": 1000},
            "priority": 5,
            "stackable": True,
        },
    ]
    snap = parse_rule_set_snapshot({"version": 7, "currency": "USD", "rules": rules})
    index = CompiledRuleIndex.from_snapshot(snap)

    baseline = optimize_pricing(cart, index, CTX, NOW).quote
    base_applied = [(a.rule, a.units, a.saving) for a in baseline.trace.applied]
    base_rejected = [(r.rule, r.reason) for r in baseline.trace.rejected]
    base_lines = [
        (
            ln.line_id,
            ln.direct_discount_minor,
            ln.allocated_order_discount_minor,
            ln.final_minor,
            [
                (u.unit_id, u.direct_discount_minor, u.allocated_order_discount_minor, u.paid_minor)
                for u in ln.unit_allocations
            ],
        )
        for ln in baseline.lines
    ]

    for i in range(runs):
        q = optimize_pricing(cart, index, CTX, NOW).quote
        if q.final_total_minor != baseline.final_total_minor:
            raise AssertionError(f"Run {i}: final_total mismatch")
        if [(a.rule, a.units, a.saving) for a in q.trace.applied] != base_applied:
            raise AssertionError(f"Run {i}: applied mismatch")
        if [(r.rule, r.reason) for r in q.trace.rejected] != base_rejected:
            raise AssertionError(f"Run {i}: rejected mismatch")
        cur_lines = [
            (
                ln.line_id,
                ln.direct_discount_minor,
                ln.allocated_order_discount_minor,
                ln.final_minor,
                [
                    (u.unit_id, u.direct_discount_minor, u.allocated_order_discount_minor, u.paid_minor)
                    for u in ln.unit_allocations
                ],
            )
            for ln in q.lines
        ]
        if cur_lines != base_lines:
            raise AssertionError(f"Run {i}: lines/unit allocations mismatch")

    print(f"RUNS={runs}")
    print(f"FINAL_TOTAL_MINOR={baseline.final_total_minor}")
    print(f"APPLIED={base_applied}")
    print(f"REJECTED={base_rejected}")
    print(
        f"LINE_ALLOCATIONS={[(ln.line_id, ln.allocated_order_discount_minor, ln.final_minor) for ln in baseline.lines]}"
    )
    print(f"ALL_{runs}_IDENTICAL=True")


if __name__ == "__main__":
    main()
