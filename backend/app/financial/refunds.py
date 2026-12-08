"""Partial and full return refund calculations preserving original quote discounts.

Refunds are computed strictly from the original ``PricingQuoteResult`` line and
unit allocations—never recalculated against current promotion rules.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.core.exceptions import MoneyError, RefundValidationError
from app.domain.pricing import (
    LinePricingBreakdown,
    PricingQuoteResult,
    UnitPricingAllocation,
)
from app.financial.allocator import allocate_discount_minor
from app.financial.money import Money, require_strict_int


@dataclass(frozen=True, slots=True)
class LineReturnRequest:
    """Request to return a quantity (or specific unit_ids) from one quote line."""

    line_id: str
    quantity: int | None = None
    unit_ids: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class LineReturnRefund:
    """Calculated refund breakdown for one returned line."""

    line_id: str
    returned_quantity: int
    returned_unit_ids: tuple[str, ...]
    original_gross_minor: int
    discount_deducted_minor: int
    refund_minor: int


@dataclass(frozen=True, slots=True)
class OrderReturnRefund:
    """Calculated refund result across one or more returned lines."""

    currency: str
    rule_set_version: int
    line_refunds: tuple[LineReturnRefund, ...]
    total_refund_minor: int

    @property
    def total_refund_money(self) -> Money:
        """Return total refund as a Money value object."""
        return Money(self.total_refund_minor, self.currency)


def resolve_line_unit_allocations(
    line: LinePricingBreakdown,
) -> tuple[UnitPricingAllocation, ...]:
    """Return preserved unit allocations, or derive them deterministically if absent."""
    if line.unit_allocations:
        return line.unit_allocations

    # Spread line's direct and order discounts deterministically across identical units
    # using largest remainder (ties to last unit).
    direct_splits = allocate_discount_minor(
        line.direct_discount_minor,
        [line.unit_price_minor] * line.quantity,
    )
    remaining_weights = [
        line.unit_price_minor - direct for direct in direct_splits
    ]
    order_splits = allocate_discount_minor(
        line.allocated_order_discount_minor,
        remaining_weights,
    )
    units: list[UnitPricingAllocation] = []
    for idx in range(line.quantity):
        total_disc = direct_splits[idx] + order_splits[idx]
        units.append(
            UnitPricingAllocation(
                unit_id=f"{line.line_id}#unit-{idx + 1}",
                line_id=line.line_id,
                sku=line.sku,
                original_minor=line.unit_price_minor,
                direct_discount_minor=direct_splits[idx],
                allocated_order_discount_minor=order_splits[idx],
                total_discount_minor=total_disc,
                paid_minor=line.unit_price_minor - total_disc,
            )
        )
    return tuple(units)


def calculate_order_return_refund(
    quote: PricingQuoteResult,
    line_requests: Sequence[LineReturnRequest],
    *,
    already_returned_unit_ids: frozenset[str] = frozenset(),
) -> OrderReturnRefund:
    """Compute exact minor-unit refunds for partial or full returns.

    Args:
        quote: The immutable original ``PricingQuoteResult``.
        line_requests: Lines and quantities or explicit ``unit_ids`` to return.
        already_returned_unit_ids: Unit IDs already refunded in prior returns.
    """
    if not line_requests:
        raise RefundValidationError("Return request must include at least one line")

    lines_by_id: dict[str, LinePricingBreakdown] = {
        line.line_id: line for line in quote.lines
    }
    seen_line_ids: set[str] = set()
    claimed_unit_ids: set[str] = set(already_returned_unit_ids)
    line_refunds: list[LineReturnRefund] = []

    for req in line_requests:
        if req.line_id in seen_line_ids:
            raise RefundValidationError(
                f"Duplicate line_id in return request: {req.line_id!r}"
            )
        seen_line_ids.add(req.line_id)

        line = lines_by_id.get(req.line_id)
        if line is None:
            raise RefundValidationError(
                f"Line {req.line_id!r} not found in quote"
            )

        if (req.quantity is None and req.unit_ids is None) or (
            req.quantity is not None and req.unit_ids is not None
        ):
            raise RefundValidationError(
                f"Specify exactly one of quantity or unit_ids for line {req.line_id!r}"
            )

        unit_allocs = resolve_line_unit_allocations(line)
        units_by_id = {u.unit_id: u for u in unit_allocs}

        if req.unit_ids is not None:
            if not req.unit_ids:
                raise RefundValidationError(
                    f"unit_ids cannot be empty for line {req.line_id!r}"
                )
            selected_units: list[UnitPricingAllocation] = []
            for uid in req.unit_ids:
                unit = units_by_id.get(uid)
                if unit is None:
                    raise RefundValidationError(
                        f"Unit {uid!r} does not belong to line {req.line_id!r}"
                    )
                if uid in claimed_unit_ids:
                    raise RefundValidationError(
                        f"Unit {uid!r} has already been returned"
                    )
                claimed_unit_ids.add(uid)
                selected_units.append(unit)
        else:
            try:
                qty = require_strict_int(req.quantity, field_name="quantity")
            except MoneyError as exc:
                raise RefundValidationError(str(exc)) from exc
            if qty <= 0:
                raise RefundValidationError(
                    f"Return quantity must be positive, got {qty}"
                )
            available_units = [
                u for u in unit_allocs if u.unit_id not in claimed_unit_ids
            ]
            if qty > len(available_units):
                raise RefundValidationError(
                    f"Cannot return {qty} units of line {req.line_id!r}; "
                    f"only {len(available_units)} remaining"
                )
            selected_units = available_units[:qty]
            for u in selected_units:
                claimed_unit_ids.add(u.unit_id)

        original_gross = sum(u.original_minor for u in selected_units)
        discount_deducted = sum(u.total_discount_minor for u in selected_units)
        refund_minor = sum(u.paid_minor for u in selected_units)

        line_refunds.append(
            LineReturnRefund(
                line_id=line.line_id,
                returned_quantity=len(selected_units),
                returned_unit_ids=tuple(u.unit_id for u in selected_units),
                original_gross_minor=original_gross,
                discount_deducted_minor=discount_deducted,
                refund_minor=refund_minor,
            )
        )

    total_refund = sum(lr.refund_minor for lr in line_refunds)
    return OrderReturnRefund(
        currency=quote.currency,
        rule_set_version=quote.rule_set_version,
        line_refunds=tuple(line_refunds),
        total_refund_minor=total_refund,
    )


def calculate_partial_returns_from_quantities(
    quote: PricingQuoteResult,
    line_quantities: Mapping[str, int],
    *,
    prior_returned_quantities: Mapping[str, int] | None = None,
) -> OrderReturnRefund:
    """Convenience helper accepting ``{line_id: qty}`` and prior returned counts."""
    prior_map = prior_returned_quantities or {}
    already_returned_ids: set[str] = set()
    lines_by_id = {line.line_id: line for line in quote.lines}

    for line_id, prior_qty in prior_map.items():
        try:
            validated_prior = require_strict_int(prior_qty, field_name="prior_qty")
        except MoneyError as exc:
            raise RefundValidationError(str(exc)) from exc
        if validated_prior < 0:
            raise RefundValidationError(
                f"prior_qty cannot be negative for {line_id!r}: {validated_prior}"
            )
        line = lines_by_id.get(line_id)
        if line is None:
            raise RefundValidationError(f"Line {line_id!r} not found in quote")
        if validated_prior > line.quantity:
            raise RefundValidationError(
                f"prior_qty ({validated_prior}) exceeds line quantity ({line.quantity})"
            )
        unit_allocs = resolve_line_unit_allocations(line)
        for u in unit_allocs[:validated_prior]:
            already_returned_ids.add(u.unit_id)

    requests = [
        LineReturnRequest(line_id=lid, quantity=qty)
        for lid, qty in line_quantities.items()
    ]
    return calculate_order_return_refund(
        quote,
        requests,
        already_returned_unit_ids=frozenset(already_returned_ids),
    )
