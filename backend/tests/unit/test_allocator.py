"""Unit tests for largest-remainder discount allocation."""

import pytest

from app.core.exceptions import AllocationError, CurrencyMismatchError
from app.financial.allocator import allocate_discount_minor, allocate_money_discount
from app.financial.money import Money


class TestLargestRemainderAllocation:
    """Verify Aptos P3 allocation rules, tie-breaking, and edge cases."""

    def test_aptos_worked_example_1000_across_three_lines(self) -> None:
        # Aptos P3 p.8: $10.00 (1000) spread across three $10.00 lines -> [333, 333, 334]
        result = allocate_discount_minor(1000, [1000, 1000, 1000])
        assert result == [333, 333, 334]
        assert sum(result) == 1000

    def test_ties_always_break_to_last_line(self) -> None:
        # 2 minor units across 4 equal lines -> last 2 lines get 1 each
        assert allocate_discount_minor(2, [500, 500, 500, 500]) == [0, 0, 1, 1]
        # 1 minor unit across 2 equal lines -> last line gets 1
        assert allocate_discount_minor(1, [100, 100]) == [0, 1]

    def test_unequal_weights_with_distinct_remainders(self) -> None:
        # weights [100, 200, 300], total=600, discount=100:
        # exact: 16.666, 33.333, 50.000 -> base [16, 33, 50], rem [400, 200, 0], leftover=1
        result = allocate_discount_minor(100, [100, 200, 300])
        assert result == [17, 33, 50]
        assert sum(result) == 100

    def test_zero_weight_lines_receive_zero(self) -> None:
        result = allocate_discount_minor(100, [0, 500, 0, 500, 0])
        assert result == [0, 50, 0, 50, 0]
        assert sum(result) == 100

    def test_zero_discount_returns_all_zeros(self) -> None:
        assert allocate_discount_minor(0, [1000, 2000, 0]) == [0, 0, 0]
        assert allocate_discount_minor(0, []) == []

    def test_full_discount_equals_weights(self) -> None:
        weights = [450, 0, 1250, 300]
        result = allocate_discount_minor(sum(weights), weights)
        assert result == weights

    def test_single_line_gets_full_discount(self) -> None:
        assert allocate_discount_minor(375, [1000]) == [375]

    @pytest.mark.parametrize(
        "bad_discount,weights",
        [
            (-1, [100]),
            (True, [100]),
            (False, [100]),
            (10.5, [100]),
            (1, []),
            (1, [0, 0]),
            (101, [50, 50]),
        ],
    )
    def test_invalid_inputs_rejected(
        self, bad_discount: object, weights: list[int]
    ) -> None:
        with pytest.raises(AllocationError):
            allocate_discount_minor(bad_discount, weights)  # type: ignore[arg-type]

    @pytest.mark.parametrize("bad_weight", [-1, True, 5.5, "100"])
    def test_invalid_weights_rejected(self, bad_weight: object) -> None:
        with pytest.raises(AllocationError):
            allocate_discount_minor(10, [100, bad_weight])  # type: ignore[list-item]

    def test_money_wrapper_enforces_currency_match(self) -> None:
        res = allocate_money_discount(
            Money(1000, "USD"),
            [Money(1000, "USD"), Money(1000, "USD"), Money(1000, "USD")],
        )
        assert res == [Money(333, "USD"), Money(333, "USD"), Money(334, "USD")]

        with pytest.raises(CurrencyMismatchError):
            allocate_money_discount(
                Money(100, "USD"),
                [Money(100, "USD"), Money(100, "INR")],
            )
