"""Unit tests for Cart, CartItem, CartUnit expansion, and CustomerContext."""

import pytest
from pydantic import ValidationError

from app.core.exceptions import CartValidationError
from app.domain.cart import Cart, CartItem, CustomerContext
from app.financial.money import Money


class TestCartAndUnits:
    """Verify deterministic unit expansion, uniqueness, and input validation."""

    def test_unit_expansion_is_deterministic_and_unique_with_duplicate_skus(self) -> None:
        cart = Cart(
            currency="usd",
            items=(
                CartItem(
                    line_id="L1",
                    sku="shirt",
                    category="apparel",
                    quantity=2,
                    unit_price_minor=2000,
                ),
                CartItem(
                    line_id="L2",
                    sku="shirt",
                    category="apparel",
                    quantity=1,
                    unit_price_minor=2500,
                ),
                CartItem(
                    line_id="L3",
                    sku="cap",
                    category="accessories",
                    quantity=1,
                    unit_price_minor=1000,
                ),
            ),
        )

        assert cart.currency == "USD"
        assert cart.total_units == 4
        assert cart.subtotal_minor == 7500
        assert cart.subtotal_money == Money(7500, "USD")

        units = cart.units
        assert [u.unit_index for u in units] == [0, 1, 2, 3]
        assert [u.line_unit_index for u in units] == [0, 1, 0, 0]
        assert [u.line_id for u in units] == ["L1", "L1", "L2", "L3"]
        assert [u.unit_id for u in units] == [
            "L1:0:shirt",
            "L1:1:shirt",
            "L2:2:shirt",
            "L3:3:cap",
        ]
        # Globally unique
        assert len({u.unit_id for u in units}) == 4

    def test_empty_cart_has_zero_subtotal(self) -> None:
        cart = Cart(currency="USD", items=())
        assert cart.total_units == 0
        assert cart.subtotal_minor == 0
        assert cart.units == ()

    def test_duplicate_line_id_rejected(self) -> None:
        with pytest.raises(CartValidationError):
            Cart(
                currency="USD",
                items=(
                    CartItem(
                        line_id="L1",
                        sku="shirt",
                        category="apparel",
                        quantity=1,
                        unit_price_minor=1000,
                    ),
                    CartItem(
                        line_id="L1",
                        sku="cap",
                        category="accessories",
                        quantity=1,
                        unit_price_minor=500,
                    ),
                ),
            )

    @pytest.mark.parametrize("bad_qty", [0, -1, True, False, 1.5])
    def test_invalid_quantity_rejected(self, bad_qty: object) -> None:
        with pytest.raises((ValidationError, CartValidationError)):
            CartItem(
                line_id="L1",
                sku="shirt",
                category="apparel",
                quantity=bad_qty,  # type: ignore[arg-type]
                unit_price_minor=1000,
            )

    @pytest.mark.parametrize("bad_price", [-1, True, False, 19.99])
    def test_invalid_unit_price_rejected(self, bad_price: object) -> None:
        with pytest.raises((ValidationError, CartValidationError)):
            CartItem(
                line_id="L1",
                sku="shirt",
                category="apparel",
                quantity=1,
                unit_price_minor=bad_price,  # type: ignore[arg-type]
            )

    def test_empty_identifiers_rejected(self) -> None:
        with pytest.raises((ValidationError, CartValidationError)):
            CartItem(
                line_id="  ",
                sku="shirt",
                category="apparel",
                quantity=1,
                unit_price_minor=1000,
            )

    def test_customer_context_validation(self) -> None:
        ctx = CustomerContext(
            customer_id="cust-123",
            branch_id="branch-4",
            monthly_visit_count=3,
            redeemed_rule_ids_30d=frozenset({"R-ONCE"}),
        )
        assert ctx.customer_id == "cust-123"
        assert ctx.monthly_visit_count == 3
        assert "R-ONCE" in ctx.redeemed_rule_ids_30d

        with pytest.raises(CartValidationError):
            CustomerContext(customer_id="   ")
        with pytest.raises(ValidationError):
            CustomerContext(customer_id="c1", monthly_visit_count=0)
        with pytest.raises(ValidationError):
            CustomerContext(customer_id="c1", monthly_visit_count=True)  # type: ignore[arg-type]
