"""Integer minor-unit Money value object and arithmetic helpers.

All monetary values are stored strictly as Python ``int`` minor units (e.g., cents).
``bool`` and ``float`` values are explicitly rejected.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.exceptions import CurrencyMismatchError, MoneyError

BPS_SCALE = 10_000
BPS_HALF_ROUND = 5_000


def require_strict_int(value: Any, *, field_name: str = "value") -> int:
    """Validate that a value is a strict integer and not a bool or float."""
    if type(value) is int:
        return value
    if isinstance(value, bool) or not isinstance(value, int):
        raise MoneyError(
            f"{field_name} must be an int (not {type(value).__name__})"
        )
    return value


def validate_minor_units(
    value: Any,
    *,
    allow_zero: bool = True,
    allow_negative: bool = False,
    field_name: str = "amount_minor",
) -> int:
    """Validate an integer minor-unit monetary amount."""
    amount = require_strict_int(value, field_name=field_name)
    if not allow_negative and amount < 0:
        raise MoneyError(f"{field_name} cannot be negative: {amount}")
    if not allow_zero and amount == 0:
        raise MoneyError(f"{field_name} must be strictly positive: {amount}")
    return amount


def validate_currency(currency: Any) -> str:
    """Validate an ISO-style 3-letter uppercase currency code."""
    if not isinstance(currency, str):
        raise MoneyError(
            f"currency must be a 3-letter string, got {type(currency).__name__}"
        )
    normalized = currency.strip().upper()
    if len(normalized) != 3 or not normalized.isalpha() or not normalized.isascii():
        raise MoneyError(f"Invalid currency code: {currency!r}")
    return normalized


def calculate_percentage_discount_minor(
    amount_minor: int,
    percent_bps: int,
) -> int:
    """Compute a percentage discount in integer minor units.

    Uses basis points (1% = 100 bps, 100% = 10,000 bps) with deterministic
    ROUND_HALF_UP integer rounding: ``(amount_minor * percent_bps + 5000) // 10000``.
    The returned discount is guaranteed to satisfy ``0 <= discount <= amount_minor``.
    """
    amount = validate_minor_units(amount_minor, field_name="amount_minor")
    bps = require_strict_int(percent_bps, field_name="percent_bps")
    if bps < 0 or bps > BPS_SCALE:
        raise MoneyError(f"percent_bps must be between 0 and {BPS_SCALE}, got {bps}")
    if amount == 0 or bps == 0:
        return 0
    if bps == BPS_SCALE:
        return amount
    discount = (amount * bps + BPS_HALF_ROUND) // BPS_SCALE
    return min(discount, amount)


@dataclass(frozen=True, slots=True)
class Money:
    """Immutable monetary value in integer minor units with explicit currency."""

    amount_minor: int
    currency: str

    def __post_init__(self) -> None:
        validated_amount = validate_minor_units(
            self.amount_minor,
            allow_zero=True,
            allow_negative=False,
            field_name="amount_minor",
        )
        validated_currency = validate_currency(self.currency)
        object.__setattr__(self, "amount_minor", validated_amount)
        object.__setattr__(self, "currency", validated_currency)

    @classmethod
    def zero(cls, currency: str) -> Money:
        """Return a zero-amount Money instance for the given currency."""
        return cls(amount_minor=0, currency=currency)

    def _ensure_same_currency(self, other: Money) -> None:
        if not isinstance(other, Money):
            raise MoneyError(f"Expected Money, got {type(other).__name__}")
        if self.currency != other.currency:
            raise CurrencyMismatchError(
                f"Currency mismatch: {self.currency} vs {other.currency}"
            )

    def add(self, other: Money) -> Money:
        """Add two Money values of the same currency."""
        self._ensure_same_currency(other)
        return Money(self.amount_minor + other.amount_minor, self.currency)

    def subtract(self, other: Money) -> Money:
        """Subtract another Money value, failing if result would be negative."""
        self._ensure_same_currency(other)
        result = self.amount_minor - other.amount_minor
        if result < 0:
            raise MoneyError(
                f"Subtraction would result in negative Money: "
                f"{self.amount_minor} - {other.amount_minor}"
            )
        return Money(result, self.currency)

    def multiply_qty(self, quantity: int) -> Money:
        """Multiply monetary amount by a non-negative integer quantity."""
        qty = validate_minor_units(quantity, allow_zero=True, field_name="quantity")
        return Money(self.amount_minor * qty, self.currency)

    def percentage_discount(self, percent_bps: int) -> Money:
        """Return the percentage discount Money amount (ROUND_HALF_UP)."""
        discount = calculate_percentage_discount_minor(self.amount_minor, percent_bps)
        return Money(discount, self.currency)

    def min_with(self, other: Money) -> Money:
        """Return the smaller of two same-currency Money values."""
        self._ensure_same_currency(other)
        return self if self.amount_minor <= other.amount_minor else other

    def max_with(self, other: Money) -> Money:
        """Return the larger of two same-currency Money values."""
        self._ensure_same_currency(other)
        return self if self.amount_minor >= other.amount_minor else other

    def __add__(self, other: Money) -> Money:
        return self.add(other)

    def __sub__(self, other: Money) -> Money:
        return self.subtract(other)

    def __lt__(self, other: Money) -> bool:
        self._ensure_same_currency(other)
        return self.amount_minor < other.amount_minor

    def __le__(self, other: Money) -> bool:
        self._ensure_same_currency(other)
        return self.amount_minor <= other.amount_minor

    def __gt__(self, other: Money) -> bool:
        self._ensure_same_currency(other)
        return self.amount_minor > other.amount_minor

    def __ge__(self, other: Money) -> bool:
        self._ensure_same_currency(other)
        return self.amount_minor >= other.amount_minor

    def format_minor_as_decimal(self, minor_digits: int = 2) -> str:
        """Format integer minor units as a decimal string without using float."""
        scale = 10**minor_digits
        major, rem = divmod(self.amount_minor, scale)
        if minor_digits == 0:
            return f"{major} {self.currency}"
        return f"{major}.{rem:0{minor_digits}d} {self.currency}"
