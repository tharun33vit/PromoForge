"""Pricing output, explanation trace, and line/unit breakdown domain models."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from app.core.exceptions import MoneyError
from app.financial.money import validate_currency


class RejectionReason(StrEnum):
    """Standard deterministic reasons a promotion rule was not applied."""

    WORSE_TOTAL = "worse_total"
    EXCLUSIVE_WITH = "exclusive_with"
    UNIT_CONFLICT = "unit_conflict"
    NOT_ELIGIBLE = "not_eligible"
    NO_MATCHING_UNITS = "no_matching_units"
    BELOW_THRESHOLD = "below_threshold"
    VISIT_MISMATCH = "visit_mismatch"
    ALREADY_REDEEMED_30D = "already_redeemed_30d"
    INACTIVE = "inactive"
    OUTSIDE_VALIDITY_WINDOW = "outside_validity_window"
    ZERO_SAVING = "zero_saving"
    BUDGET_EXHAUSTED = "budget_exhausted"


class OptimalityStatus(StrEnum):
    """Optimizer completion status."""

    OPTIMAL = "OPTIMAL"
    FEASIBLE_NOT_PROVEN = "FEASIBLE_NOT_PROVEN"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    BUDGET_EXHAUSTED_FALLBACK = "BUDGET_EXHAUSTED_FALLBACK"
    INCOMPLETE_CANDIDATES = "INCOMPLETE_CANDIDATES"
    NO_PROMOTIONS = "NO_PROMOTIONS"


class AppliedPromotion(BaseModel):
    """An applied promotion entry in the pricing explanation trace."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule: str
    units: tuple[str, ...] = ()
    saving: StrictInt = Field(ge=0)


class RejectedPromotion(BaseModel):
    """A rejected promotion entry with an explicit reason."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule: str
    reason: str


class PricingTrace(BaseModel):
    """Auditable pricing explanation trace matching Aptos P3 format."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    applied: tuple[AppliedPromotion, ...] = ()
    rejected: tuple[RejectedPromotion, ...] = ()
    version: StrictInt = Field(ge=1)


class OptimizationMetadata(BaseModel):
    """Deterministic search metrics for pricing optimization."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    nodes_explored: StrictInt = Field(ge=0)
    candidates_considered: StrictInt = Field(ge=0)
    pruned_branches: StrictInt = Field(ge=0)
    search_budget: StrictInt = Field(ge=1)
    optimality_status: OptimalityStatus
    best_lower_bound_minor: StrictInt | None = Field(default=None, ge=0)
    optimality_gap_minor: StrictInt | None = Field(default=None, ge=0)
    elapsed_ms: float | None = Field(default=None, ge=0.0)


class UnitPricingAllocation(BaseModel):
    """Preserved per-unit original price, discount, and paid amount for partial returns."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_id: str
    line_id: str
    sku: str
    original_minor: StrictInt = Field(ge=0)
    direct_discount_minor: StrictInt = Field(ge=0)
    allocated_order_discount_minor: StrictInt = Field(ge=0)
    total_discount_minor: StrictInt = Field(ge=0)
    paid_minor: StrictInt = Field(ge=0)

    @model_validator(mode="after")
    def _validate_unit_conservation(self) -> UnitPricingAllocation:
        if (
            self.direct_discount_minor + self.allocated_order_discount_minor
            != self.total_discount_minor
        ):
            raise ValueError(
                "unit direct + allocated order discount must equal total_discount_minor"
            )
        if self.total_discount_minor > self.original_minor:
            raise ValueError("unit total_discount_minor cannot exceed original_minor")
        if self.original_minor - self.total_discount_minor != self.paid_minor:
            raise ValueError("unit paid_minor must equal original_minor - total_discount_minor")
        return self


class LinePricingBreakdown(BaseModel):
    """Preserved per-line pricing and discount allocation breakdown."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    line_id: str
    sku: str
    quantity: StrictInt = Field(ge=1)
    unit_price_minor: StrictInt = Field(ge=0)
    original_minor: StrictInt = Field(ge=0)
    direct_discount_minor: StrictInt = Field(ge=0)
    allocated_order_discount_minor: StrictInt = Field(ge=0)
    total_discount_minor: StrictInt = Field(ge=0)
    final_minor: StrictInt = Field(ge=0)
    unit_allocations: tuple[UnitPricingAllocation, ...] = ()

    @model_validator(mode="after")
    def _validate_line_conservation(self) -> LinePricingBreakdown:
        if self.quantity * self.unit_price_minor != self.original_minor:
            raise ValueError("line original_minor must equal quantity * unit_price_minor")
        if (
            self.direct_discount_minor + self.allocated_order_discount_minor
            != self.total_discount_minor
        ):
            raise ValueError(
                "line direct + allocated order discount must equal total_discount_minor"
            )
        if self.total_discount_minor > self.original_minor:
            raise ValueError("line total_discount_minor cannot exceed original_minor")
        if self.original_minor - self.total_discount_minor != self.final_minor:
            raise ValueError("line final_minor must equal original_minor - total_discount_minor")
        if self.unit_allocations:
            if len(self.unit_allocations) != self.quantity:
                raise ValueError("unit_allocations length must match line quantity")
            if len({u.unit_id for u in self.unit_allocations}) != self.quantity:
                raise ValueError("unit_allocations must have unique unit_ids")
            if sum(u.original_minor for u in self.unit_allocations) != self.original_minor:
                raise ValueError("sum of unit original_minor must equal line original_minor")
            if sum(u.total_discount_minor for u in self.unit_allocations) != self.total_discount_minor:
                raise ValueError(
                    "sum of unit total_discount_minor must equal line total_discount_minor"
                )
            if sum(u.paid_minor for u in self.unit_allocations) != self.final_minor:
                raise ValueError("sum of unit paid_minor must equal line final_minor")
        return self


class PricingQuoteResult(BaseModel):
    """Complete deterministic output of pricing a cart under a rule-set version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: str
    rule_set_version: StrictInt = Field(ge=1)
    original_total_minor: StrictInt = Field(ge=0)
    total_discount_minor: StrictInt = Field(ge=0)
    final_total_minor: StrictInt = Field(ge=0)
    lines: tuple[LinePricingBreakdown, ...] = ()
    trace: PricingTrace
    optimization: OptimizationMetadata | None = None

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _validate_quote_conservation(self) -> PricingQuoteResult:
        if self.trace.version != self.rule_set_version:
            raise ValueError("trace.version must match rule_set_version")
        if self.total_discount_minor > self.original_total_minor:
            raise ValueError("total_discount_minor cannot exceed original_total_minor")
        if self.original_total_minor - self.total_discount_minor != self.final_total_minor:
            raise ValueError("final_total_minor must equal original_total_minor - total_discount_minor")
        if sum(line.original_minor for line in self.lines) != self.original_total_minor:
            raise ValueError("sum of line original_minor must equal original_total_minor")
        if sum(line.total_discount_minor for line in self.lines) != self.total_discount_minor:
            raise ValueError("sum of line total_discount_minor must equal total_discount_minor")
        if sum(line.final_minor for line in self.lines) != self.final_total_minor:
            raise ValueError("sum of line final_minor must equal final_total_minor")
        return self
