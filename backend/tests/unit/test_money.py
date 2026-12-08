"""Unit tests for integer minor-unit Money arithmetic and validation."""

import pytest

from app.core.exceptions import CurrencyMismatchError, MoneyError
from app.financial.money import Money, calculate_percentage_discount_minor


class TestMoneyValidation:
    """Validate strict integer minor-unit and currency checks."""

    def test_valid_money_creation_normalizes_currency(self) -> None:
        m = Money(1250, "usd")
        assert m.amount_minor == 1250
        assert m.currency == "USD"
        assert m.format_minor_as_decimal() == "12.50 USD"

    def test_zero_amount_is_allowed(self) -> None:
        m = Money.zero("USD")
        assert m.amount_minor == 0
        assert m.currency == "USD"

    @pytest.mark.parametrize("bad_amount", [True, False, 12.50, 0.0, "100", None])
    def test_rejects_bool_float_and_non_int_amounts(self, bad_amount: object) -> None:
        with pytest.raises(MoneyError):
            Money(bad_amount, "USD")  # type: ignore[arg-type]

    def test_rejects_negative_amount(self) -> None:
        with pytest.raises(MoneyError):
            Money(-1, "USD")

    @pytest.mark.parametrize("bad_currency", ["", "US", "USDD", "123", "U$D", 123, None])
    def test_rejects_invalid_currency(self, bad_currency: object) -> None:
        with pytest.raises(MoneyError):
            Money(100, bad_currency)  # type: ignore[arg-type]


class TestMoneyArithmetic:
    """Verify integer arithmetic and currency safety."""

    def test_add_and_subtract_same_currency(self) -> None:
        a = Money(2000, "USD")
        b = Money(750, "USD")
        assert (a + b) == Money(2750, "USD")
        assert (a - b) == Money(1250, "USD")
        assert (a - a) == Money.zero("USD")

    def test_subtract_resulting_in_negative_raises(self) -> None:
        a = Money(500, "USD")
        b = Money(501, "USD")
        with pytest.raises(MoneyError):
            _ = a - b

    def test_currency_mismatch_raises(self) -> None:
        usd = Money(1000, "USD")
        inr = Money(1000, "INR")
        with pytest.raises(CurrencyMismatchError):
            _ = usd + inr
        with pytest.raises(CurrencyMismatchError):
            _ = usd - inr
        with pytest.raises(CurrencyMismatchError):
            _ = usd < inr

    def test_multiply_qty_rejects_bool_and_negative(self) -> None:
        price = Money(500, "USD")
        assert price.multiply_qty(0) == Money.zero("USD")
        assert price.multiply_qty(3) == Money(1500, "USD")
        with pytest.raises(MoneyError):
            price.multiply_qty(True)  # type: ignore[arg-type]
        with pytest.raises(MoneyError):
            price.multiply_qty(-2)


class TestPercentageDiscountCalculation:
    """Verify deterministic basis-point percentage discounts and boundaries."""

    def test_exact_percentage_examples(self) -> None:
        # Aptos P3 worked example: 40% off $20.00 (2000 minor units) = $8.00 (800)
        assert Money(2000, "USD").percentage_discount(4000) == Money(800, "USD")
        assert calculate_percentage_discount_minor(1000, 1500) == 150

    def test_percentage_boundaries(self) -> None:
        assert calculate_percentage_discount_minor(0, 5000) == 0
        assert calculate_percentage_discount_minor(999, 0) == 0
        assert calculate_percentage_discount_minor(999, 10_000) == 999
        # 50% of 1 minor unit -> 0.5 -> ROUND_HALF_UP -> 1 minor unit
        assert calculate_percentage_discount_minor(1, 5000) == 1
        # 49.99% of 1 minor unit -> 0.4999 -> ROUND_HALF_UP -> 0 minor units
        assert calculate_percentage_discount_minor(1, 4999) == 0

    @pytest.mark.parametrize("bad_bps", [-1, 10_001, True, False, 15.5])
    def test_invalid_bps_rejected(self, bad_bps: object) -> None:
        with pytest.raises(MoneyError):
            calculate_percentage_discount_minor(1000, bad_bps)  # type: ignore[arg-type]
