"""HTTP request and response schemas for cart pricing, persisted quotes, and replay."""

from __future__ import annotations

import math
from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

from app.core.exceptions import MoneyError
from app.db.models import PricingQuoteModel
from app.db.repositories.quotes import (
    PersistedOptimizerConfig,
    ReplayStatus,
    ReplayVerificationResult,
    TerminationReason,
)
from app.domain.cart import Cart, CustomerContext
from app.domain.pricing import (
    LinePricingBreakdown,
    OptimizationMetadata,
    PricingQuoteResult,
    PricingTrace,
)
from app.financial.money import validate_currency


def _clean_non_empty(value: str, field_name: str, *, max_len: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    cleaned = value.strip()
    if max_len is not None and len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length {max_len}")
    return cleaned


class QuoteCustomerRequest(BaseModel):
    """Customer metadata submitted when requesting a pricing quote."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    customer_id: str
    branch_id: str | None = None
    monthly_visit_count: StrictInt = Field(default=1, ge=1)

    @field_validator("customer_id")
    @classmethod
    def _check_customer_id(cls, value: str) -> str:
        return _clean_non_empty(value, "customer_id", max_len=128)

    @field_validator("branch_id")
    @classmethod
    def _check_branch_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_non_empty(value, "branch_id", max_len=128)


class PricingQuoteRequest(BaseModel):
    """HTTP request to price a cart against the active rule-set version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_code: str = "default"
    cart: Cart
    customer: QuoteCustomerRequest
    evaluated_at: datetime | None = None
    max_nodes: StrictInt | None = Field(default=None, ge=1, le=100_000)
    max_time_ms: float | None = Field(default=None, gt=0.0, le=5000.0)
    enable_decomposition: StrictBool = True

    @field_validator("rule_set_code")
    @classmethod
    def _check_rule_set_code(cls, value: str) -> str:
        return _clean_non_empty(value, "rule_set_code", max_len=64)

    @field_validator("max_time_ms")
    @classmethod
    def _check_finite_max_time_ms(cls, value: float | None) -> float | None:
        if value is not None and not math.isfinite(value):
            raise ValueError("max_time_ms must be a finite positive number")
        return value


class PricingQuoteResponse(BaseModel):
    """Pricing quote result returned upon persisted quote creation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    quote_id: UUID
    rule_set_id: UUID
    rule_set_code: str
    rule_set_version_id: UUID
    rule_set_version: StrictInt = Field(ge=1)
    currency: str
    evaluated_at: datetime
    created_at: datetime
    original_total_minor: StrictInt = Field(ge=0)
    total_discount_minor: StrictInt = Field(ge=0)
    final_total_minor: StrictInt = Field(ge=0)
    lines: tuple[LinePricingBreakdown, ...]
    trace: PricingTrace
    optimization: OptimizationMetadata | None = None
    is_search_space_complete: StrictBool
    termination_reason: TerminationReason

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _validate_conservation(self) -> PricingQuoteResponse:
        if self.trace.version != self.rule_set_version:
            raise ValueError("trace.version must match rule_set_version")
        if self.original_total_minor - self.total_discount_minor != self.final_total_minor:
            raise ValueError("final_total_minor must equal original - total_discount")
        return self

    @classmethod
    def from_domain_and_model(
        cls,
        *,
        quote_row: PricingQuoteModel,
        rule_set_code: str,
        quote: PricingQuoteResult,
    ) -> PricingQuoteResponse:
        return cls(
            quote_id=quote_row.id,
            rule_set_id=quote_row.rule_set_id,
            rule_set_code=rule_set_code,
            rule_set_version_id=quote_row.rule_set_version_id,
            rule_set_version=quote.rule_set_version,
            currency=quote.currency,
            evaluated_at=quote_row.evaluated_at,
            created_at=quote_row.created_at,
            original_total_minor=quote.original_total_minor,
            total_discount_minor=quote.total_discount_minor,
            final_total_minor=quote.final_total_minor,
            lines=quote.lines,
            trace=quote.trace,
            optimization=quote.optimization,
            is_search_space_complete=quote_row.is_search_space_complete,
            termination_reason=quote_row.termination_reason,  # type: ignore[arg-type]
        )


class PersistedQuoteResponse(BaseModel):
    """Full historical quote record including frozen inputs, config, and stored result."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    quote_id: UUID
    rule_set_id: UUID
    rule_set_version_id: UUID
    rule_set_version: StrictInt = Field(ge=1)
    currency: str
    cart_input: Cart
    customer_context: CustomerContext
    evaluated_at: datetime
    created_at: datetime
    engine_version: str
    engine_build_id: str
    optimizer_config: PersistedOptimizerConfig
    is_search_space_complete: StrictBool
    termination_reason: TerminationReason
    quote: PricingQuoteResult

    @classmethod
    def from_model(cls, row: PricingQuoteModel) -> PersistedQuoteResponse:
        quote_obj = PricingQuoteResult.model_validate(
            {
                "currency": row.currency,
                "rule_set_version": row.rule_set_version_number,
                "original_total_minor": row.original_total_minor,
                "total_discount_minor": row.total_discount_minor,
                "final_total_minor": row.final_total_minor,
                "lines": row.lines_json,
                "trace": row.pricing_trace_json,
                "optimization": row.optimization_json,
            }
        )
        return cls(
            quote_id=row.id,
            rule_set_id=row.rule_set_id,
            rule_set_version_id=row.rule_set_version_id,
            rule_set_version=row.rule_set_version_number,
            currency=row.currency,
            cart_input=Cart.model_validate(row.cart_input_json),
            customer_context=CustomerContext.model_validate(row.customer_context_json),
            evaluated_at=row.evaluated_at,
            created_at=row.created_at,
            engine_version=row.engine_version,
            engine_build_id=row.engine_build_id,
            optimizer_config=PersistedOptimizerConfig.model_validate(
                row.optimizer_config_json
            ),
            is_search_space_complete=row.is_search_space_complete,
            termination_reason=row.termination_reason,  # type: ignore[arg-type]
            quote=quote_obj,
        )


class QuoteReplayResponse(BaseModel):
    """Historical quote replay & integrity verification response."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    quote_id: UUID
    verification_status: ReplayStatus
    rule_set_id: UUID
    rule_set_version_id: UUID
    rule_set_version: StrictInt = Field(ge=1)
    termination_reason: TerminationReason
    stored_engine_version: str
    stored_engine_build_id: str
    quote: PricingQuoteResult
    recomputed_quote: PricingQuoteResult | None = None
    mismatch_details: str | None = None

    @classmethod
    def from_replay_result(
        cls, res: ReplayVerificationResult
    ) -> QuoteReplayResponse:
        return cls(
            quote_id=res.quote_id,
            verification_status=res.verification_status,
            rule_set_id=res.rule_set_id,
            rule_set_version_id=res.rule_set_version_id,
            rule_set_version=res.rule_set_version_number,
            termination_reason=res.termination_reason,  # type: ignore[arg-type]
            stored_engine_version=res.stored_engine_version,
            stored_engine_build_id=res.stored_engine_build_id,
            quote=res.quote,
            recomputed_quote=res.recomputed_quote,
            mismatch_details=res.mismatch_details,
        )
