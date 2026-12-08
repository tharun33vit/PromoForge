"""Unit tests for partial and full return refund calculations."""

import pytest

from app.core.exceptions import RefundValidationError
from app.domain.pricing import (
    LinePricingBreakdown,
    PricingQuoteResult,
    PricingTrace,
    UnitPricingAllocation,
)
from app.financial.allocator import allocate_discount_minor
from app.financial.money import Money
from app.financial.refunds import (
    LineReturnRequest,
    calculate_order_return_refund,
    calculate_partial_returns_from_quantities,
)


def _make_three_line_worked_example_quote() -> PricingQuoteResult:
    """Build Aptos P3 p.8 worked example: 3 lines x $10.00, $10.00 order discount."""
    discounts = allocate_discount_minor(1000, [1000, 1000, 1000])
    assert discounts == [333, 333, 334]
    lines = tuple(
        LinePricingBreakdown(
            line_id=f"L{idx + 1}",
            sku=f"item-{idx + 1}",
            quantity=1,
            unit_price_minor=1000,
            original_minor=1000,
            direct_discount_minor=0,
            allocated_order_discount_minor=disc,
            total_discount_minor=disc,
            final_minor=1000 - disc,
        )
        for idx, disc in enumerate(discounts)
    )
    return PricingQuoteResult(
        currency="USD",
        rule_set_version=12,
        original_total_minor=3000,
        total_discount_minor=1000,
        final_total_minor=2000,
        lines=lines,
        trace=PricingTrace(version=12),
    )


def _make_multi_unit_quote() -> PricingQuoteResult:
    """Build a multi-unit quote with preserved unit-level allocations."""
    return PricingQuoteResult(
        currency="USD",
        rule_set_version=5,
        original_total_minor=4000,
        total_discount_minor=1200,
        final_total_minor=2800,
        lines=(
            LinePricingBreakdown(
                line_id="L1",
                sku="shirt",
                quantity=3,
                unit_price_minor=1000,
                original_minor=3000,
                direct_discount_minor=600,
                allocated_order_discount_minor=400,
                total_discount_minor=1000,
                final_minor=2000,
                unit_allocations=(
                    UnitPricingAllocation(
                        unit_id="L1:0:shirt",
                        line_id="L1",
                        sku="shirt",
                        original_minor=1000,
                        direct_discount_minor=600,
                        allocated_order_discount_minor=100,
                        total_discount_minor=700,
                        paid_minor=300,
                    ),
                    UnitPricingAllocation(
                        unit_id="L1:1:shirt",
                        line_id="L1",
                        sku="shirt",
                        original_minor=1000,
                        direct_discount_minor=0,
                        allocated_order_discount_minor=150,
                        total_discount_minor=150,
                        paid_minor=850,
                    ),
                    UnitPricingAllocation(
                        unit_id="L1:2:shirt",
                        line_id="L1",
                        sku="shirt",
                        original_minor=1000,
                        direct_discount_minor=0,
                        allocated_order_discount_minor=150,
                        total_discount_minor=150,
                        paid_minor=850,
                    ),
                ),
            ),
            LinePricingBreakdown(
                line_id="L2",
                sku="cap",
                quantity=1,
                unit_price_minor=1000,
                original_minor=1000,
                direct_discount_minor=0,
                allocated_order_discount_minor=200,
                total_discount_minor=200,
                final_minor=800,
                unit_allocations=(
                    UnitPricingAllocation(
                        unit_id="L2:3:cap",
                        line_id="L2",
                        sku="cap",
                        original_minor=1000,
                        direct_discount_minor=0,
                        allocated_order_discount_minor=200,
                        total_discount_minor=200,
                        paid_minor=800,
                    ),
                ),
            ),
        ),
        trace=PricingTrace(version=5),
    )


class TestPartialReturns:
    """Verify partial return calculations, order independence, and error paths."""

    def test_aptos_worked_example_partial_return(self) -> None:
        # Aptos P3 p.8: returning the line carrying 334 discount refunds 666 minor units
        quote = _make_three_line_worked_example_quote()
        res = calculate_partial_returns_from_quantities(quote, {"L3": 1})
        assert res.total_refund_minor == 666
        assert res.total_refund_money == Money(666, "USD")
        assert res.line_refunds[0].discount_deducted_minor == 334

    def test_different_line_return_orders_conserve_exact_paid_total(self) -> None:
        quote = _make_three_line_worked_example_quote()

        # Order A: L1 -> L2 -> L3
        r1 = calculate_partial_returns_from_quantities(quote, {"L1": 1})
        r2 = calculate_partial_returns_from_quantities(
            quote, {"L2": 1}, prior_returned_quantities={"L1": 1}
        )
        r3 = calculate_partial_returns_from_quantities(
            quote, {"L3": 1}, prior_returned_quantities={"L1": 1, "L2": 1}
        )
        assert (r1.total_refund_minor, r2.total_refund_minor, r3.total_refund_minor) == (
            667,
            667,
            666,
        )
        assert r1.total_refund_minor + r2.total_refund_minor + r3.total_refund_minor == 2000

        # Order B: L3 -> L1 -> L2
        b1 = calculate_partial_returns_from_quantities(quote, {"L3": 1})
        b2 = calculate_partial_returns_from_quantities(
            quote, {"L1": 1}, prior_returned_quantities={"L3": 1}
        )
        b3 = calculate_partial_returns_from_quantities(
            quote, {"L2": 1}, prior_returned_quantities={"L3": 1, "L1": 1}
        )
        assert b1.total_refund_minor + b2.total_refund_minor + b3.total_refund_minor == 2000

    def test_sequential_partial_returns_on_multi_unit_line(self) -> None:
        quote = _make_multi_unit_quote()
        # Return 1 unit at a time on L1 (paid: 300, 850, 850 -> sum = 2000)
        step1 = calculate_order_return_refund(quote, [LineReturnRequest("L1", quantity=1)])
        claimed = frozenset(step1.line_refunds[0].returned_unit_ids)

        step2 = calculate_order_return_refund(
            quote,
            [LineReturnRequest("L1", quantity=1)],
            already_returned_unit_ids=claimed,
        )
        claimed = claimed | frozenset(step2.line_refunds[0].returned_unit_ids)

        step3 = calculate_order_return_refund(
            quote,
            [LineReturnRequest("L1", quantity=1)],
            already_returned_unit_ids=claimed,
        )
        assert step1.total_refund_minor == 300
        assert step2.total_refund_minor == 850
        assert step3.total_refund_minor == 850
        assert (
            step1.total_refund_minor + step2.total_refund_minor + step3.total_refund_minor
            == 2000
        )

    def test_explicit_unit_ids_return_in_reverse_order(self) -> None:
        quote = _make_multi_unit_quote()
        # Return L1:2:shirt first (850), then remaining two (300 + 850 = 1150)
        first = calculate_order_return_refund(
            quote,
            [LineReturnRequest("L1", unit_ids=("L1:2:shirt",))],
        )
        assert first.total_refund_minor == 850

        second = calculate_order_return_refund(
            quote,
            [LineReturnRequest("L1", unit_ids=("L1:1:shirt", "L1:0:shirt"))],
            already_returned_unit_ids=frozenset(first.line_refunds[0].returned_unit_ids),
        )
        assert second.total_refund_minor == 1150
        assert first.total_refund_minor + second.total_refund_minor == 2000

    def test_repeated_and_invalid_returns_rejected(self) -> None:
        quote = _make_multi_unit_quote()

        # Repeated return of already-returned unit
        with pytest.raises(RefundValidationError):
            calculate_order_return_refund(
                quote,
                [LineReturnRequest("L2", quantity=1)],
                already_returned_unit_ids=frozenset({"L2:3:cap"}),
            )

        # Over-quantity return
        with pytest.raises(RefundValidationError):
            calculate_order_return_refund(
                quote, [LineReturnRequest("L1", quantity=4)]
            )

        # Zero / negative / bool quantity
        for bad_qty in (0, -1, True):
            with pytest.raises(RefundValidationError):
                calculate_order_return_refund(
                    quote, [LineReturnRequest("L1", quantity=bad_qty)]
                )

        # Unknown line_id
        with pytest.raises(RefundValidationError):
            calculate_order_return_refund(
                quote, [LineReturnRequest("NOPE", quantity=1)]
            )

        # Empty requests
        with pytest.raises(RefundValidationError):
            calculate_order_return_refund(quote, [])

        # Duplicate line_id in single request
        with pytest.raises(RefundValidationError):
            calculate_order_return_refund(
                quote,
                [
                    LineReturnRequest("L1", quantity=1),
                    LineReturnRequest("L1", quantity=1),
                ],
            )
