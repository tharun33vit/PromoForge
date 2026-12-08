"""Cart, CartItem, CartUnit, and CustomerContext domain models."""

from __future__ import annotations

from functools import cached_property

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from app.core.exceptions import CartValidationError, MoneyError
from app.financial.money import Money, validate_currency


def _validate_non_empty_str(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CartValidationError(f"{field_name} must be a non-empty string")
    return value.strip()


class CartItem(BaseModel):
    """A single line in a shopping cart."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    line_id: str
    sku: str
    category: str
    quantity: StrictInt = Field(ge=1)
    unit_price_minor: StrictInt = Field(ge=0)

    @field_validator("line_id", "sku", "category")
    @classmethod
    def _check_non_empty(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "field")
        return _validate_non_empty_str(value, field_name)

    @property
    def line_subtotal_minor(self) -> int:
        """Total pre-discount price for this line in integer minor units."""
        return self.quantity * self.unit_price_minor


class CartUnit(BaseModel):
    """An individual physical unit expanded deterministically from a CartItem."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_index: StrictInt = Field(ge=0)
    line_unit_index: StrictInt = Field(ge=0)
    unit_id: str
    line_id: str
    sku: str
    category: str
    unit_price_minor: StrictInt = Field(ge=0)


class CustomerContext(BaseModel):
    """Customer and channel context used for rule eligibility checks."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    customer_id: str
    branch_id: str | None = None
    monthly_visit_count: StrictInt = Field(default=1, ge=1)
    redeemed_rule_ids_30d: frozenset[str] = Field(default_factory=frozenset)

    @field_validator("customer_id")
    @classmethod
    def _check_customer_id(cls, value: str) -> str:
        return _validate_non_empty_str(value, "customer_id")

    @field_validator("branch_id")
    @classmethod
    def _check_branch_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_non_empty_str(value, "branch_id")


class Cart(BaseModel):
    """Immutable shopping cart with deterministic unit expansion."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: str = "USD"
    items: tuple[CartItem, ...] = ()

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise CartValidationError(str(exc)) from exc

    @model_validator(mode="after")
    def _validate_unique_lines(self) -> Cart:
        seen_line_ids: set[str] = set()
        for item in self.items:
            if item.line_id in seen_line_ids:
                raise CartValidationError(
                    f"Duplicate line_id in cart: {item.line_id!r}"
                )
            seen_line_ids.add(item.line_id)
        return self

    @cached_property
    def units(self) -> tuple[CartUnit, ...]:
        """Expand cart lines deterministically into globally unique CartUnits."""
        expanded: list[CartUnit] = []
        global_index = 0
        for item in self.items:
            for line_unit_idx in range(item.quantity):
                unit_id = f"{item.line_id}:{global_index}:{item.sku}"
                expanded.append(
                    CartUnit(
                        unit_index=global_index,
                        line_unit_index=line_unit_idx,
                        unit_id=unit_id,
                        line_id=item.line_id,
                        sku=item.sku,
                        category=item.category,
                        unit_price_minor=item.unit_price_minor,
                    )
                )
                global_index += 1
        return tuple(expanded)

    @property
    def total_units(self) -> int:
        """Total number of individual units across all lines."""
        return len(self.units)

    @cached_property
    def subtotal_minor(self) -> int:
        """Pre-discount cart subtotal in integer minor units."""
        return sum(item.line_subtotal_minor for item in self.items)

    @property
    def subtotal_money(self) -> Money:
        """Pre-discount cart subtotal as a Money value object."""
        return Money(self.subtotal_minor, self.currency)
