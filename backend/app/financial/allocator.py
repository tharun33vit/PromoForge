"""Exact integer discount allocation using the largest-remainder method."""

from __future__ import annotations

from collections.abc import Sequence

from app.core.exceptions import AllocationError, CurrencyMismatchError, MoneyError
from app.financial.money import Money, require_strict_int


def _validate_non_negative_int(value: object, field_name: str) -> int:
    try:
        num = require_strict_int(value, field_name=field_name)
    except MoneyError as exc:
        raise AllocationError(str(exc)) from exc
    if num < 0:
        raise AllocationError(f"{field_name} cannot be negative: {num}")
    return num


def allocate_discount_minor(
    discount_minor: int,
    weights_minor: Sequence[int],
) -> list[int]:
    """Spread an integer discount across weighted lines using largest remainder.

    Tie-breaking rule (per Aptos P3 worked example):
        Remainders are ranked largest-first; equal remainders break ties to the
        **last line** (highest index).

    Invariants guaranteed on return:
        - ``sum(result) == discount_minor``
        - ``0 <= result[i] <= weights_minor[i]`` for every ``i``
        - Zero-weight lines always receive ``0``
        - Deterministic for identical inputs
    """
    discount = _validate_non_negative_int(discount_minor, "discount_minor")
    weights = [
        _validate_non_negative_int(w, f"weights_minor[{idx}]")
        for idx, w in enumerate(weights_minor)
    ]

    if not weights:
        if discount == 0:
            return []
        raise AllocationError("Cannot allocate positive discount across empty lines")

    total_weight = sum(weights)
    if discount > total_weight:
        raise AllocationError(
            f"discount_minor ({discount}) exceeds total eligible weight ({total_weight})"
        )

    if discount == 0:
        return [0] * len(weights)

    if discount == total_weight:
        return list(weights)

    bases: list[int] = [0] * len(weights)
    remainders: list[int] = [0] * len(weights)

    for idx, weight in enumerate(weights):
        if weight == 0:
            continue
        base, rem = divmod(discount * weight, total_weight)
        bases[idx] = base
        remainders[idx] = rem

    leftover = discount - sum(bases)
    if leftover > 0:
        # Only lines with remaining capacity (bases[i] < weights[i]) can absorb +1.
        # Sort key (-remainder, -idx) gives largest remainder first, ties to last line.
        eligible_indices = [i for i, w in enumerate(weights) if bases[i] < w]
        eligible_indices.sort(key=lambda i: (-remainders[i], -i))
        for idx in eligible_indices[:leftover]:
            bases[idx] += 1

    return bases


def allocate_money_discount(
    discount: Money,
    line_weights: Sequence[Money],
) -> list[Money]:
    """Currency-checked Money wrapper around ``allocate_discount_minor``."""
    for item in line_weights:
        if item.currency != discount.currency:
            raise CurrencyMismatchError(
                f"Currency mismatch in allocation: {discount.currency} vs {item.currency}"
            )
    allocations = allocate_discount_minor(
        discount.amount_minor,
        [item.amount_minor for item in line_weights],
    )
    return [Money(amount, discount.currency) for amount in allocations]
