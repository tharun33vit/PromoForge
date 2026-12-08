"""HTTP request and response schemas for 30-day promotion redemptions."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from app.db.models import PromotionRedemptionModel

RedemptionStatusLiteral = Literal["RESERVED", "CONFIRMED", "RELEASED", "EXPIRED"]


def _clean_non_empty(value: str, field_name: str, *, max_len: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    cleaned = value.strip()
    if max_len is not None and len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length {max_len}")
    return cleaned


class RedemptionReserveRequest(BaseModel):
    """Request to acquire a short-TTL reservation hold for a 30-day offer.

    ``order_id`` is intentionally excluded on initial reservation to enforce
    Phase 4A single-binding confirmation semantics at the API boundary.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_code: str = "default"
    customer_id: str
    rule_id: str
    branch_id: str | None = None
    quote_id: UUID | None = None
    ttl_seconds: StrictInt | None = Field(default=None, ge=1, le=86_400)

    @field_validator("rule_set_code")
    @classmethod
    def _check_rule_set_code(cls, value: str) -> str:
        return _clean_non_empty(value, "rule_set_code", max_len=64)

    @field_validator("customer_id", "rule_id")
    @classmethod
    def _check_required_ids(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "field")
        return _clean_non_empty(value, field_name, max_len=128)

    @field_validator("branch_id")
    @classmethod
    def _check_branch_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_non_empty(value, "branch_id", max_len=128)


class RedemptionConfirmRequest(BaseModel):
    """Request to confirm a RESERVED hold and start the 30-day lock window."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: str | None = None

    @field_validator("order_id")
    @classmethod
    def _check_order_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_non_empty(value, "order_id", max_len=128)


class RedemptionResponse(BaseModel):
    """Serialized state of a promotion redemption claim across lifecycle transitions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    redemption_id: UUID
    rule_set_id: UUID
    rule_set_version_id: UUID
    quote_id: UUID | None = None
    customer_id: str
    rule_id: str
    branch_id: str | None = None
    order_id: str | None = None
    status: RedemptionStatusLiteral
    ttl_seconds: StrictInt = Field(ge=1)
    window_days: StrictInt = Field(ge=1)
    reserved_at: datetime
    expires_at: datetime
    effective_from: datetime
    active_until: datetime
    confirmed_at: datetime | None = None
    released_at: datetime | None = None

    @classmethod
    def from_model(cls, row: PromotionRedemptionModel) -> RedemptionResponse:
        return cls(
            redemption_id=row.id,
            rule_set_id=row.rule_set_id,
            rule_set_version_id=row.rule_set_version_id,
            quote_id=row.quote_id,
            customer_id=row.customer_id,
            rule_id=row.rule_id,
            branch_id=row.branch_id,
            order_id=row.order_id,
            status=row.status,  # type: ignore[arg-type]
            ttl_seconds=row.ttl_seconds,
            window_days=row.window_days,
            reserved_at=row.reserved_at,
            expires_at=row.expires_at,
            effective_from=row.effective_from,
            active_until=row.active_until,
            confirmed_at=row.confirmed_at,
            released_at=row.released_at,
        )


class RedemptionEligibilityResponse(BaseModel):
    """Customer 30-day promotion eligibility status within a rule set."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_id: UUID
    rule_set_code: str
    customer_id: str
    rule_id: str | None = None
    eligible: bool
    active_redeemed_rule_ids: tuple[str, ...]


ReservationResponse = RedemptionResponse
ConfirmationResponse = RedemptionResponse
ReleaseResponse = RedemptionResponse
