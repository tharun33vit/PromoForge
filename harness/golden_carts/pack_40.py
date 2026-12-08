"""40 adversarial and boundary golden carts (G01-G40) for Phase 3 verification.

Each GoldenCase carries cart, rules, customer context, evaluation timestamp,
optional budget/candidate-cap overrides, and exact expected assertions.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import OptimalityStatus
from app.engine.optimizer import SearchBudget

DEFAULT_NOW = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
DEFAULT_CUST = CustomerContext(customer_id="golden-cust-1")


@dataclass(frozen=True, slots=True)
class GoldenCase:
    """Single canonical golden test scenario."""

    case_id: str
    description: str
    cart: Cart
    rules: tuple[dict, ...]
    expected_subtotal_minor: int
    expected_final_minor: int
    expected_status: OptimalityStatus
    customer: CustomerContext = DEFAULT_CUST
    evaluated_at: datetime = DEFAULT_NOW
    budget: SearchBudget | None = None
    max_candidates_per_rule: int = 1024
    max_total_candidates: int = 4096
    expected_baseline_final_minor: int | None = None
    expected_lower_bound_minor: int | None = None
    expected_gap_minor: int | None = None
    verify_against_bruteforce: bool = True


def _cart(currency: str, *specs: tuple[str, str, str, int, int]) -> Cart:
    return Cart(
        currency=currency,
        items=tuple(
            CartItem(
                line_id=line_id,
                sku=sku,
                category=cat,
                quantity=qty,
                unit_price_minor=price,
            )
            for line_id, sku, cat, qty, price in specs
        ),
    )


def build_golden_pack_40() -> tuple[GoldenCase, ...]:
    """Return all 40 golden test scenarios G01..G40 in deterministic order."""
    cases: list[GoldenCase] = []

    # G01: Classic BXGY greedy trap (5000 -> baseline 4000, opt 3400)
    cases.append(
        GoldenCase(
            case_id="G01",
            description="Greedy BXGY trap vs split percentage discount",
            cart=_cart("USD", ("L1", "shirt", "apparel", 2, 2000), ("L2", "cap", "acc", 1, 1000)),
            rules=(
                {"rule_id": "X", "name": "B2G1", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["shirt"], "buy_quantity": 2, "get_scope": "item", "get_targets": ["cap"], "get_quantity": 1, "priority": 10},
                {"rule_id": "Y", "name": "40% shirt", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 4000, "priority": 5},
            ),
            expected_subtotal_minor=5000,
            expected_baseline_final_minor=4000,
            expected_final_minor=3400,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G02: Bundle trap over 2x unit discounts (6000 -> baseline 5200, opt 4800)
    cases.append(
        GoldenCase(
            case_id="G02",
            description="Bundle saving 800 blocks two 30% unit discounts saving 1200",
            cart=_cart("USD", ("L1", "a", "cat", 2, 2000), ("L2", "b", "cat", 2, 1000)),
            rules=(
                {"rule_id": "BND", "name": "A+B", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 2}, {"target_scope": "item", "target": "b", "quantity": 1}], "bundle_price_minor": 4200, "priority": 10},
                {"rule_id": "PCT", "name": "30% off A", "rule_type": "percentage", "target_scope": "item", "targets": ["a"], "percent_bps": 3000, "priority": 5},
            ),
            expected_subtotal_minor=6000,
            expected_baseline_final_minor=5200,
            expected_final_minor=4800,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G03: Small bundle vs unit percentage pair (2000 -> baseline 1300, opt 1200)
    cases.append(
        GoldenCase(
            case_id="G03",
            description="Small cart bundle 700 vs dual 40% unit savings 800",
            cart=_cart("USD", ("L1", "a", "c", 1, 1000), ("L2", "b", "c", 1, 1000)),
            rules=(
                {"rule_id": "BND", "name": "A+B 1300", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 1}, {"target_scope": "item", "target": "b", "quantity": 1}], "bundle_price_minor": 1300, "priority": 10},
                {"rule_id": "UA", "name": "40% A", "rule_type": "percentage", "target_scope": "item", "targets": ["a"], "percent_bps": 4000, "priority": 5},
                {"rule_id": "UB", "name": "40% B", "rule_type": "percentage", "target_scope": "item", "targets": ["b"], "percent_bps": 4000, "priority": 5},
            ),
            expected_subtotal_minor=2000,
            expected_baseline_final_minor=1300,
            expected_final_minor=1200,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G04: 3-unit bundle vs 3 single-unit 40% (4000 -> baseline 2600, opt 2400)
    cases.append(
        GoldenCase(
            case_id="G04",
            description="3-unit bundle saving 1400 vs 40% across all units saving 1600",
            cart=_cart("USD", ("L1", "shirt", "app", 2, 1500), ("L2", "cap", "acc", 1, 1000)),
            rules=(
                {"rule_id": "BND", "name": "2shirt+cap=2600", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "shirt", "quantity": 2}, {"target_scope": "item", "target": "cap", "quantity": 1}], "bundle_price_minor": 2600},
                {"rule_id": "PS", "name": "40% shirt", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 4000},
                {"rule_id": "PC", "name": "40% cap", "rule_type": "percentage", "target_scope": "item", "targets": ["cap"], "percent_bps": 4000},
            ),
            expected_subtotal_minor=4000,
            expected_baseline_final_minor=2600,
            expected_final_minor=2400,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G05: Greedy bundle saving 1400 blocks two 1000 unit + 400 stackable order (5000 -> baseline 3600, opt 2600)
    cases.append(
        GoldenCase(
            case_id="G05",
            description="Bundle saving 1400 blocks 2x1000 unit + 400 exclusive order saving 2400",
            cart=_cart("USD", ("L1", "shirt", "app", 2, 2000), ("L2", "cap", "acc", 1, 1000)),
            rules=(
                {"rule_id": "BND", "name": "2shirt+cap=3600", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "shirt", "quantity": 2}, {"target_scope": "item", "target": "cap", "quantity": 1}], "bundle_price_minor": 3600, "exclusivity_group": "G-05", "priority": 10},
                {"rule_id": "PS", "name": "50% off shirt", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 5000, "stackable": False, "priority": 5},
                {"rule_id": "ORD", "name": "400 off >= 2500", "rule_type": "order_spend_threshold", "threshold_minor": 2500, "reward": {"kind": "fixed", "amount_minor": 400}, "exclusivity_group": "G-05", "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=5000,
            expected_baseline_final_minor=3600,
            expected_final_minor=2600,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G06: Bundle saving 1200 blocks 800+800+400 unit savings totaling 2000 (6000 -> baseline 4800, opt 4000)
    cases.append(
        GoldenCase(
            case_id="G06",
            description="Greedy 1200 off blocks 800+800 coat + 400 hat unit savings",
            cart=_cart("USD", ("L1", "coat", "out", 2, 2500), ("L2", "hat", "acc", 1, 1000)),
            rules=(
                {"rule_id": "BND", "name": "Coat+Hat=4800", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "coat", "quantity": 2}, {"target_scope": "item", "target": "hat", "quantity": 1}], "bundle_price_minor": 4800},
                {"rule_id": "FC", "name": "800 off coat", "rule_type": "fixed", "target_scope": "item", "targets": ["coat"], "amount_minor": 800},
                {"rule_id": "FH", "name": "400 off hat", "rule_type": "fixed", "target_scope": "item", "targets": ["hat"], "amount_minor": 400},
            ),
            expected_subtotal_minor=6000,
            expected_baseline_final_minor=4800,
            expected_final_minor=4000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G07: Multi-unit bundle vs dual percentage (6000 -> baseline 5000, opt 4500)
    cases.append(
        GoldenCase(
            case_id="G07",
            description="Bundle saving 1000 vs 30% on 2 coats saving 1500",
            cart=_cart("USD", ("L1", "coat", "out", 2, 2500), ("L2", "hat", "acc", 1, 1000)),
            rules=(
                {"rule_id": "BND", "name": "Coat2+Hat=5000", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "coat", "quantity": 2}, {"target_scope": "item", "target": "hat", "quantity": 1}], "bundle_price_minor": 5000},
                {"rule_id": "PC", "name": "30% coat", "rule_type": "percentage", "target_scope": "item", "targets": ["coat"], "percent_bps": 3000},
            ),
            expected_subtotal_minor=6000,
            expected_baseline_final_minor=5000,
            expected_final_minor=4500,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G08: Equal-price same-pool BXGY buy role + stackable SKU discount (4000 -> 1000)
    cases.append(
        GoldenCase(
            case_id="G08",
            description="Equal-price BXGY preserves buy-polo/free-tee pairing with 50% stackable polo",
            cart=_cart("USD", ("L1", "polo", "apparel", 1, 2000), ("L2", "tee", "apparel", 1, 2000)),
            rules=(
                {"rule_id": "BXGY", "name": "B1G1 apparel", "rule_type": "buy_x_get_y", "buy_scope": "category", "buy_targets": ["apparel"], "buy_quantity": 1, "get_scope": "category", "get_targets": ["apparel"], "get_quantity": 1},
                {"rule_id": "ST", "name": "50% polo", "rule_type": "percentage", "target_scope": "item", "targets": ["polo"], "percent_bps": 5000, "stackable": True},
            ),
            expected_subtotal_minor=4000,
            expected_final_minor=1000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G09: Greedy 800 vs dual 600 (5000 -> baseline 4200, opt 3800)
    cases.append(
        GoldenCase(
            case_id="G09",
            description="Greedy 800 off blocks 2x 600 unit fixed discounts",
            cart=_cart("USD", ("L1", "a", "c", 2, 2000), ("L2", "b", "c", 1, 1000)),
            rules=(
                {"rule_id": "BX", "name": "B2G1 800", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 2}, {"target_scope": "item", "target": "b", "quantity": 1}], "bundle_price_minor": 4200},
                {"rule_id": "FA", "name": "600 off A", "rule_type": "fixed", "target_scope": "item", "targets": ["a"], "amount_minor": 600},
            ),
            expected_subtotal_minor=5000,
            expected_baseline_final_minor=4200,
            expected_final_minor=3800,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G10: Greedy 800 bundle vs 700+700 unit + 600 exclusive order (7000 -> baseline 6200, opt 5000)
    cases.append(
        GoldenCase(
            case_id="G10",
            description="Greedy 800 bundle blocks 2x700 unit plus 600 exclusive order",
            cart=_cart("USD", ("L1", "a", "c", 1, 1000), ("L2", "b", "c", 2, 3000)),
            rules=(
                {"rule_id": "BND", "name": "A+2B=6200", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 1}, {"target_scope": "item", "target": "b", "quantity": 2}], "bundle_price_minor": 6200, "exclusivity_group": "G-10", "priority": 10},
                {"rule_id": "FB", "name": "700 off B", "rule_type": "fixed", "target_scope": "item", "targets": ["b"], "amount_minor": 700, "priority": 5},
                {"rule_id": "ORD", "name": "600 off >= 5000", "rule_type": "order_spend_threshold", "threshold_minor": 5000, "reward": {"kind": "fixed", "amount_minor": 600}, "exclusivity_group": "G-10", "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=7000,
            expected_baseline_final_minor=6200,
            expected_final_minor=5000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G11: Greedy 900 bundle vs 2x650 unit savings (3000 -> baseline 2100, opt 1700)
    cases.append(
        GoldenCase(
            case_id="G11",
            description="Bundle 900 off 2x1500 blocks 2x650 unit discounts totaling 1300",
            cart=_cart("USD", ("L1", "a", "c", 2, 1500)),
            rules=(
                {"rule_id": "BND", "name": "2xA=2100", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 2}], "bundle_price_minor": 2100},
                {"rule_id": "UA", "name": "650 off A", "rule_type": "fixed", "target_scope": "item", "targets": ["a"], "amount_minor": 650},
            ),
            expected_subtotal_minor=3000,
            expected_baseline_final_minor=2100,
            expected_final_minor=1700,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G12: 3-unit bundle saving 1200 vs 3x 500 = 1500 (8000 -> baseline 6800, opt 6500)
    cases.append(
        GoldenCase(
            case_id="G12",
            description="Three-SKU bundle 1200 vs three 500 unit discounts 1500",
            cart=_cart("USD", ("L1", "a", "c", 1, 3000), ("L2", "b", "c", 1, 3000), ("L3", "d", "c", 1, 2000)),
            rules=(
                {"rule_id": "BND", "name": "A+B+D=6800", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 1}, {"target_scope": "item", "target": "b", "quantity": 1}, {"target_scope": "item", "target": "d", "quantity": 1}], "bundle_price_minor": 6800},
                {"rule_id": "ALL5", "name": "500 off cat c", "rule_type": "fixed", "target_scope": "category", "targets": ["c"], "amount_minor": 500},
            ),
            expected_subtotal_minor=8000,
            expected_baseline_final_minor=6800,
            expected_final_minor=6500,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G13: Multi-tier BXGY contiguous (4 shirts -> B1G1 x 2 frees two 1000 units = 2000)
    cases.append(
        GoldenCase(
            case_id="G13",
            description="Multi-tier B1G1 applies twice across 4 mixed-price units",
            cart=_cart("INR", ("L1", "jacket", "b", 2, 3000), ("L2", "sock", "g", 1, 500), ("L3", "cap", "g", 1, 1000), ("L4", "belt", "g", 1, 2000)),
            rules=(
                {"rule_id": "BXGY", "name": "Buy jacket get g", "currency": "INR", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["jacket"], "buy_quantity": 1, "get_scope": "category", "get_targets": ["g"], "get_quantity": 1},
            ),
            expected_subtotal_minor=9500,
            expected_final_minor=8000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G14: Partial overlap BXGY counterexample (K_feasible=1, not 2!)
    cases.append(
        GoldenCase(
            case_id="G14",
            description="Partial overlap BXGY respects K_feasible=1 and leaves expensive item paid",
            cart=_cart("USD", ("L1", "s", "s", 2, 1000), ("L2", "c", "g", 2, 5000)),
            rules=(
                {"rule_id": "BXGY", "name": "B1G1", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["s"], "buy_quantity": 1, "get_scope": "item", "get_targets": ["s", "c"], "get_quantity": 1},
            ),
            expected_subtotal_minor=12000,
            expected_final_minor=11000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G15: Exclusivity group unit vs order-level rule (pick best overall)
    cases.append(
        GoldenCase(
            case_id="G15",
            description="Cross-scope exclusivity group picks higher overall saving",
            cart=_cart("USD", ("L1", "shirt", "app", 2, 2000)),
            rules=(
                {"rule_id": "U-EXCL", "name": "600 off shirt", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 600, "exclusivity_group": "G1", "stackable": True, "priority": 10},
                {"rule_id": "O-EXCL", "name": "1500 off order", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 1500}, "exclusivity_group": "G1", "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=4000,
            expected_final_minor=2500,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G16: Two stackable percentages compound in rule priority order
    cases.append(
        GoldenCase(
            case_id="G16",
            description="Compound stackable unit + order percentages apply in canonical order",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 1000)),
            rules=(
                {"rule_id": "A", "name": "20% unit", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 2000, "stackable": True, "priority": 10},
                {"rule_id": "B", "name": "50% unit", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 5000, "stackable": True, "priority": 5},
                {"rule_id": "O1", "name": "10% order", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "percentage", "percent_bps": 1000}, "stackable": True, "priority": 10},
                {"rule_id": "O2", "name": "50 order", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 50}, "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=1000,
            expected_final_minor=310,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G17: NS unit priority lower than ST unit still runs Phase A before Phase B
    cases.append(
        GoldenCase(
            case_id="G17",
            description="Phase A non-stackable executes before Phase B stackable regardless of priority",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 1000)),
            rules=(
                {"rule_id": "ST", "name": "50% stack", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 5000, "stackable": True, "priority": 10},
                {"rule_id": "NS", "name": "20% ns", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 2000, "stackable": False, "priority": 5},
            ),
            expected_subtotal_minor=1000,
            expected_final_minor=400,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G18: Multiple stackable order discounts where order threshold boundary passes then fails
    cases.append(
        GoldenCase(
            case_id="G18",
            description="Order threshold drops below later order threshold after higher-priority order fixed",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 4000)),
            rules=(
                {"rule_id": "O1", "name": "1000 off >= 3500", "rule_type": "order_spend_threshold", "threshold_minor": 3500, "reward": {"kind": "fixed", "amount_minor": 1000}, "stackable": True, "priority": 10},
                {"rule_id": "O2", "name": "500 off >= 3500", "rule_type": "order_spend_threshold", "threshold_minor": 3500, "reward": {"kind": "fixed", "amount_minor": 500}, "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=4000,
            expected_final_minor=3000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G19: Exact verified subtotal 12500 -> final 9000 (3500 saved)
    cases.append(
        GoldenCase(
            case_id="G19",
            description="Multi-line bundle + stackable threshold yielding 9000 from 12500",
            cart=_cart("USD", ("L1", "jacket", "out", 2, 5000), ("L2", "shirt", "app", 1, 2500)),
            rules=(
                {"rule_id": "J-PCT", "name": "25% off jacket", "rule_type": "percentage", "target_scope": "item", "targets": ["jacket"], "percent_bps": 2500, "stackable": False, "priority": 10},
                {"rule_id": "O-1000", "name": "1000 off >= 9000", "rule_type": "order_spend_threshold", "threshold_minor": 9000, "reward": {"kind": "fixed", "amount_minor": 1000}, "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=12500,
            expected_final_minor=9000,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G20: Exact verified subtotal 3500 -> final 2500 (1000 saved)
    cases.append(
        GoldenCase(
            case_id="G20",
            description="NS unit vs NS order exact optimal selection (3500 -> 2500)",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 2000), ("L2", "cap", "acc", 1, 1500)),
            rules=(
                {"rule_id": "U-CAP", "name": "500 off cap", "rule_type": "fixed", "target_scope": "item", "targets": ["cap"], "amount_minor": 500, "stackable": False, "priority": 10},
                {"rule_id": "O-1000", "name": "1000 off >= 3000", "rule_type": "order_spend_threshold", "threshold_minor": 3000, "reward": {"kind": "fixed", "amount_minor": 1000}, "stackable": False, "priority": 5},
            ),
            expected_subtotal_minor=3500,
            expected_final_minor=2500,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G21: Nth visit eligibility match vs mismatch
    cases.append(
        GoldenCase(
            case_id="G21",
            description="NthVisitRule applies only on exact monthly_visit_count match",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 2000)),
            customer=CustomerContext(customer_id="c-v3", monthly_visit_count=3),
            rules=(
                {"rule_id": "V3", "name": "Visit 3 25%", "rule_type": "nth_visit", "nth_visit": 3, "reward": {"kind": "percentage", "percent_bps": 2500}, "stackable": False},
                {"rule_id": "V2", "name": "Visit 2 50%", "rule_type": "nth_visit", "nth_visit": 2, "reward": {"kind": "percentage", "percent_bps": 5000}, "stackable": False},
            ),
            expected_subtotal_minor=2000,
            expected_final_minor=1500,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G22: Once per 30 days rejection
    cases.append(
        GoldenCase(
            case_id="G22",
            description="Already redeemed rule in 30d window excluded; fallback rule wins",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 2000)),
            customer=CustomerContext(customer_id="c-30d", redeemed_rule_ids_30d=frozenset({"BIG"})),
            rules=(
                {"rule_id": "BIG", "name": "1000 off", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 1000, "customer_eligibility": {"once_per_30_days": True}},
                {"rule_id": "ALT", "name": "300 off", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 300},
            ),
            expected_subtotal_minor=2000,
            expected_final_minor=1700,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G23: Inactive and outside validity window filtering with inclusive endpoints
    cases.append(
        GoldenCase(
            case_id="G23",
            description="Validity window inclusive end timestamp applied while expired and inactive skipped",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 2000)),
            rules=(
                {"rule_id": "INACT", "name": "Inactive", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 900, "validity": {"active": False}},
                {"rule_id": "EXP", "name": "Expired", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 900, "validity": {"active": True, "valid_until": datetime(2026, 8, 10, 11, 59, tzinfo=timezone.utc)}},
                {"rule_id": "VALID-EDGE", "name": "Valid on boundary", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 400, "validity": {"active": True, "valid_from": datetime(2026, 8, 1, tzinfo=timezone.utc), "valid_until": DEFAULT_NOW}},
            ),
            expected_subtotal_minor=2000,
            expected_final_minor=1600,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G24: ROUND_HALF_UP exact 0.5 boundary rounding (5% of 10 = 0.5 -> 1; 5% of 50 = 2.5 -> 3)
    cases.append(
        GoldenCase(
            case_id="G24",
            description="Half-up minor-unit rounding rounds exact 0.5 upward",
            cart=_cart("USD", ("L1", "gum", "misc", 1, 10), ("L2", "pen", "misc", 1, 50)),
            rules=(
                {"rule_id": "PCT5", "name": "5% all", "rule_type": "percentage", "target_scope": "category", "targets": ["misc"], "percent_bps": 500},
            ),
            expected_subtotal_minor=60,
            expected_final_minor=56,  # 1 + 3 = 4 off -> 56
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G25: Canonical tie-breaking by priority DESC then rule_id ASC
    cases.append(
        GoldenCase(
            case_id="G25",
            description="Tied payable breaks by priority DESC then rule_id ASC",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 1000)),
            rules=(
                {"rule_id": "R-B", "name": "R-B", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 300, "priority": 5},
                {"rule_id": "R-A", "name": "R-A", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 300, "priority": 5},
                {"rule_id": "R-TOP", "name": "R-TOP", "rule_type": "fixed", "target_scope": "item", "targets": ["shirt"], "amount_minor": 300, "priority": 9},
            ),
            expected_subtotal_minor=1000,
            expected_final_minor=700,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G26: Full 100% off one item leaving second item only for order discount
    cases.append(
        GoldenCase(
            case_id="G26",
            description="Zero remaining unit excluded from order discount allocation weight",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 1000), ("L2", "cap", "acc", 1, 1000)),
            rules=(
                {"rule_id": "FREE-S", "name": "100% shirt", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 10_000, "stackable": False},
                {"rule_id": "ORD-400", "name": "400 off >= 500", "rule_type": "order_spend_threshold", "threshold_minor": 500, "reward": {"kind": "fixed", "amount_minor": 400}, "stackable": True},
            ),
            expected_subtotal_minor=2000,
            expected_final_minor=600,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G27: Fixed discount exceeding unit price clamped to unit price
    cases.append(
        GoldenCase(
            case_id="G27",
            description="Unit fixed discount exceeding item price clamps cleanly at zero",
            cart=_cart("USD", ("L1", "gum", "food", 2, 150)),
            rules=(
                {"rule_id": "FIX500", "name": "500 off food", "rule_type": "fixed", "target_scope": "category", "targets": ["food"], "amount_minor": 500},
            ),
            expected_subtotal_minor=300,
            expected_final_minor=0,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G28: Duplicate SKU across distinct lines sorted by price / index
    cases.append(
        GoldenCase(
            case_id="G28",
            description="Same SKU split across distinct lines picks cheaper/better unit pairing",
            cart=_cart("USD", ("L1", "shirt", "app", 1, 3000), ("L2", "shirt", "app", 1, 1000)),
            rules=(
                {"rule_id": "BX", "name": "B1G1 shirt", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["shirt"], "buy_quantity": 1, "get_scope": "item", "get_targets": ["shirt"], "get_quantity": 1},
                {"rule_id": "ST-L1", "name": "50% off shirt", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 5000, "stackable": True},
            ),
            expected_subtotal_minor=4000,
            # BX frees L2 (1000); ST takes 50% of L1 (1500) + 50% of 0 on L2 (0) = 2500 saving -> 1500
            expected_final_minor=1500,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G29: Empty cart returns NO_PROMOTIONS cleanly
    cases.append(
        GoldenCase(
            case_id="G29",
            description="Empty cart returns NO_PROMOTIONS with zero totals and LB=0",
            cart=_cart("USD"),
            rules=(
                {"rule_id": "O1", "name": "500 off >= 0", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 500}},
            ),
            expected_subtotal_minor=0,
            expected_final_minor=0,
            expected_status=OptimalityStatus.NO_PROMOTIONS,
            expected_lower_bound_minor=0,
            expected_gap_minor=0,
        )
    )

    # G30: Zero-price item returns NO_PROMOTIONS cleanly
    cases.append(
        GoldenCase(
            case_id="G30",
            description="Zero-price unit generates zero-saving rejections and NO_PROMOTIONS",
            cart=_cart("USD", ("L1", "sample", "misc", 1, 0)),
            rules=(
                {"rule_id": "F1", "name": "100 off", "rule_type": "fixed", "target_scope": "item", "targets": ["sample"], "amount_minor": 100},
            ),
            expected_subtotal_minor=0,
            expected_final_minor=0,
            expected_status=OptimalityStatus.NO_PROMOTIONS,
            expected_lower_bound_minor=0,
            expected_gap_minor=0,
        )
    )

    # G31: Bundle negative saving (bundle_price >= sum of unit prices) ignored
    cases.append(
        GoldenCase(
            case_id="G31",
            description="Bundle priced higher than component sum generates zero saving",
            cart=_cart("USD", ("L1", "a", "c", 1, 500), ("L2", "b", "c", 1, 500)),
            rules=(
                {"rule_id": "BAD-BND", "name": "Expensive bundle", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "a", "quantity": 1}, {"target_scope": "item", "target": "b", "quantity": 1}], "bundle_price_minor": 1200},
            ),
            expected_subtotal_minor=1000,
            expected_final_minor=1000,
            expected_status=OptimalityStatus.NO_PROMOTIONS,
            expected_lower_bound_minor=1000,
            expected_gap_minor=0,
        )
    )

    # G32: Stackable bundle + NS unit overlap reduces bundle saving on overlapped unit
    cases.append(
        GoldenCase(
            case_id="G32",
            description="NS fixed discount runs before stackable bundle and caps overlap cleanly",
            cart=_cart("USD", ("L1", "s1", "c", 1, 1000), ("L2", "s2", "c", 1, 1000)),
            rules=(
                {"rule_id": "U1", "name": "700 off s1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 700, "stackable": False, "priority": 10},
                {"rule_id": "BND-ST", "name": "Stack bundle 1400", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "s1", "quantity": 1}, {"target_scope": "item", "target": "s2", "quantity": 1}], "bundle_price_minor": 1400, "stackable": True, "priority": 5},
            ),
            expected_subtotal_minor=2000,
            expected_final_minor=700,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G33: Stackable order vs NS order where both stackable+NS order stack when NS unit absent
    cases.append(
        GoldenCase(
            case_id="G33",
            description="Non-stackable order stacks with stackable order when no NS unit promo is selected",
            cart=_cart("USD", ("L1", "s1", "c", 1, 2000)),
            rules=(
                {"rule_id": "ST-U", "name": "200 off s1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 200, "stackable": True, "priority": 10},
                {"rule_id": "NS-O", "name": "25% order", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "percentage", "percent_bps": 2500}, "stackable": False, "priority": 8},
                {"rule_id": "ST-O", "name": "100 order", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 100}, "stackable": True, "priority": 4},
            ),
            expected_subtotal_minor=2000,
            # 2000 - 200 = 1800; 25% of 1800 = 450 -> 1350; -100 -> 1250
            expected_final_minor=1250,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G34: Multi-currency INR non-USD preservation
    cases.append(
        GoldenCase(
            case_id="G34",
            description="INR currency preserved identically without USD leakage",
            cart=_cart("INR", ("L1", "kurta", "ethnic", 2, 1999)),
            rules=(
                {"rule_id": "INR-15", "name": "15% off kurta", "currency": "INR", "rule_type": "percentage", "target_scope": "item", "targets": ["kurta"], "percent_bps": 1500},
            ),
            expected_subtotal_minor=3998,
            # (1999*1500+5000)//10000 = 3003500//10000 = 300 each -> 600 off -> 3398
            expected_final_minor=3398,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G35: Larger 10-line disjoint SKU optimization (> 2^10 brute force limit, solvable fast via BnB)
    cases.append(
        GoldenCase(
            case_id="G35",
            description="10 disjoint NS slots + 2 NS competing rules solved instantly via multi-way slots",
            cart=_cart("USD", *((f"L{i}", f"sku{i}", "c", 1, 1000) for i in range(10))),
            rules=(
                {"rule_id": "NS-100", "name": "100 off c", "rule_type": "fixed", "target_scope": "category", "targets": ["c"], "amount_minor": 100},
                {"rule_id": "NS-200", "name": "200 off c", "rule_type": "fixed", "target_scope": "category", "targets": ["c"], "amount_minor": 200},
                {"rule_id": "ST-10", "name": "10% off c", "rule_type": "percentage", "target_scope": "category", "targets": ["c"], "percent_bps": 1000, "stackable": True},
            ),
            expected_subtotal_minor=10_000,
            # Each unit: 1000 - 200 = 800, then 10% of 800 = 80 -> 720 * 10 = 7200
            expected_final_minor=7200,
            expected_status=OptimalityStatus.OPTIMAL,
            verify_against_bruteforce=False,
        )
    )

    # G36: Order fixed reward clamped to remaining subtotal (300 - 5000 -> 0)
    cases.append(
        GoldenCase(
            case_id="G36",
            description="Order fixed reward larger than remaining subtotal clamps at zero payable",
            cart=_cart("USD", ("L1", "mug", "home", 1, 300)),
            rules=(
                {"rule_id": "ORD-BIG", "name": "5000 off", "rule_type": "order_spend_threshold", "threshold_minor": 0, "reward": {"kind": "fixed", "amount_minor": 5000}},
            ),
            expected_subtotal_minor=300,
            expected_final_minor=0,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G37: Verified golden scenario (subtotal 5000, baseline 2700 BND+FIX_SOCK, optimal 2300 PCT_SHIRT+BX_CAP)
    cases.append(
        GoldenCase(
            case_id="G37",
            description="G37: baseline 2700 (BND+FIX_SOCK saving 2300) vs optimal 2300 (PCT_SHIRT+BX_CAP saving 2700)",
            cart=_cart(
                "USD",
                ("L1", "shirt", "apparel", 2, 1800),
                ("L2", "cap", "accessories", 1, 900),
                ("L3", "sock", "accessories", 1, 500),
            ),
            rules=(
                {
                    "rule_id": "BND",
                    "name": "2 shirts + cap = 2400",
                    "rule_type": "bundle_price",
                    "components": [
                        {"target_scope": "item", "target": "shirt", "quantity": 2},
                        {"target_scope": "item", "target": "cap", "quantity": 1},
                    ],
                    "bundle_price_minor": 2400,  # saving 2100
                    "priority": 10,
                },
                {
                    "rule_id": "PCT_SHIRT",
                    "name": "50% off shirt",
                    "rule_type": "percentage",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "percent_bps": 5000,  # 900 per shirt -> 1800 total
                    "priority": 5,
                },
                {
                    "rule_id": "BX_CAP",
                    "name": "Buy 1 sock get 1 cap",
                    "rule_type": "buy_x_get_y",
                    "buy_scope": "item",
                    "buy_targets": ["sock"],
                    "buy_quantity": 1,
                    "get_scope": "item",
                    "get_targets": ["cap"],
                    "get_quantity": 1,  # saving 900
                    "priority": 5,
                },
                {
                    "rule_id": "FIX_SOCK",
                    "name": "200 off sock",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["sock"],
                    "amount_minor": 200,
                    "priority": 1,
                },
            ),
            expected_subtotal_minor=5000,
            expected_baseline_final_minor=2700,
            expected_final_minor=2300,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G38: Dense 6-rule-type scenario mixing BXGY, bundle, fixed, pct, threshold, visit
    cases.append(
        GoldenCase(
            case_id="G38",
            description="Dense multi-rule integration across all 6 Aptos P3 promotion types",
            cart=_cart(
                "USD",
                ("L1", "shirt", "apparel", 2, 1500),
                ("L2", "cap", "accessories", 1, 1000),
                ("L3", "belt", "accessories", 1, 1200),
            ),
            customer=CustomerContext(customer_id="c-dense", monthly_visit_count=2),
            rules=(
                {"rule_id": "BXGY", "name": "B2 shirt get belt", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["shirt"], "buy_quantity": 2, "get_scope": "item", "get_targets": ["belt"], "get_quantity": 1, "priority": 10},
                {"rule_id": "BND", "name": "Shirt+Cap=2000", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "shirt", "quantity": 1}, {"target_scope": "item", "target": "cap", "quantity": 1}], "bundle_price_minor": 2000, "priority": 8},
                {"rule_id": "PCT-S", "name": "20% shirt stack", "rule_type": "percentage", "target_scope": "item", "targets": ["shirt"], "percent_bps": 2000, "stackable": True, "priority": 6},
                {"rule_id": "FIX-ACC", "name": "100 off acc stack", "rule_type": "fixed", "target_scope": "category", "targets": ["accessories"], "amount_minor": 100, "stackable": True, "priority": 5},
                {"rule_id": "ORD-T", "name": "300 off >= 3000", "rule_type": "order_spend_threshold", "threshold_minor": 3000, "reward": {"kind": "fixed", "amount_minor": 300}, "stackable": True, "priority": 4},
                {"rule_id": "VST-2", "name": "10% visit 2 stack", "rule_type": "nth_visit", "nth_visit": 2, "reward": {"kind": "percentage", "percent_bps": 1000}, "stackable": True, "priority": 2},
            ),
            expected_subtotal_minor=5200,
            # BXGY(shirt0,shirt1 -> belt free: -1200; rem belt=0, shirt=1500,1500, cap=1000 -> 4000)
            # + PCT-S(-300,-300 -> 3400) + FIX-ACC(cap -100 -> 3300)
            # + ORD-T(-300 -> 3000) + VST-2(-300 -> 2700)
            # Check alternative BND(shirt0, cap: -500) + wait on shirt0: rem 1250 -> PCT-S(-250 on shirt0, -300 on shirt1) + FIX-ACC(-75 on cap, -100 on belt)? Wait brute-force verifies exact optimal!
            expected_final_minor=2700,
            expected_status=OptimalityStatus.OPTIMAL,
        )
    )

    # G39: Budget exhaustion max_nodes=1 with exact lower_bound=2700, gap=400
    cases.append(
        GoldenCase(
            case_id="G39",
            description="G39: max_nodes=1 stops at root, reporting incumbent 3100, LB 2700, gap 400",
            cart=_cart(
                "USD",
                ("L1", "s1", "c", 1, 1000),
                ("L2", "s2", "c", 1, 1000),
                ("L3", "s3", "c", 1, 1000),
                ("L4", "s4", "c", 1, 1000),
            ),
            rules=(
                {"rule_id": "B2", "name": "B2", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "s2", "quantity": 1}, {"target_scope": "item", "target": "s3", "quantity": 1}], "bundle_price_minor": 1300, "priority": 10},
                {"rule_id": "B1", "name": "B1", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "s1", "quantity": 1}, {"target_scope": "item", "target": "s2", "quantity": 1}], "bundle_price_minor": 1400, "priority": 8},
                {"rule_id": "B3", "name": "B3", "rule_type": "bundle_price", "components": [{"target_scope": "item", "target": "s3", "quantity": 1}, {"target_scope": "item", "target": "s4", "quantity": 1}], "bundle_price_minor": 1400, "priority": 8},
                {"rule_id": "U1", "name": "U1", "rule_type": "fixed", "target_scope": "item", "targets": ["s1"], "amount_minor": 100, "priority": 5},
                {"rule_id": "U4", "name": "U4", "rule_type": "fixed", "target_scope": "item", "targets": ["s4"], "amount_minor": 100, "priority": 5},
            ),
            expected_subtotal_minor=4000,
            expected_baseline_final_minor=3100,
            expected_final_minor=3100,
            expected_status=OptimalityStatus.BUDGET_EXHAUSTED,
            budget=SearchBudget(max_nodes=1),
            expected_lower_bound_minor=2700,
            expected_gap_minor=400,
            verify_against_bruteforce=False,
        )
    )

    # G40: Incomplete candidates B4G2 on 10 shirts @ 1000 with max_candidates_per_rule=64
    cases.append(
        GoldenCase(
            case_id="G40",
            description="G40: Candidate cap hit yields INCOMPLETE_CANDIDATES with LB=None, gap=None",
            cart=_cart("INR", ("L1", "shirt", "apparel", 10, 1000)),
            rules=(
                {"rule_id": "B4G2", "name": "Buy 4 Get 2", "currency": "INR", "rule_type": "buy_x_get_y", "buy_scope": "item", "buy_targets": ["shirt"], "buy_quantity": 4, "get_scope": "item", "get_targets": ["shirt"], "get_quantity": 2},
            ),
            expected_subtotal_minor=10_000,
            expected_final_minor=8000,
            expected_status=OptimalityStatus.INCOMPLETE_CANDIDATES,
            max_candidates_per_rule=64,
            expected_lower_bound_minor=None,
            expected_gap_minor=None,
            verify_against_bruteforce=False,
        )
    )

    assert len(cases) == 40
    return tuple(cases)
