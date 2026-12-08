"""Once-per-30-days promotion redemption lifecycle and eligibility endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, status

from app.api.dependencies import COMMON_ERROR_RESPONSES, get_redemption_service
from app.api.schemas.redemptions import (
    ConfirmationResponse,
    RedemptionConfirmRequest,
    RedemptionEligibilityResponse,
    RedemptionReserveRequest,
    RedemptionResponse,
    ReleaseResponse,
    ReservationResponse,
)
from app.services import RedemptionService

router = APIRouter(
    prefix="/redemptions",
    tags=["redemptions"],
    responses=COMMON_ERROR_RESPONSES,
)


@router.post(
    "/reserve",
    response_model=ReservationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Reserve a once-per-30-days promotion claim",
    description=(
        "Creates a short-TTL RESERVED claim enforced by PostgreSQL advisory locks, "
        "clock_timestamp() triggers, and a 30-day GiST exclusion constraint. Rejects "
        "initial order_id and client-supplied authoritative timestamps."
    ),
)
def reserve_redemption(
    payload: RedemptionReserveRequest,
    service: RedemptionService = Depends(get_redemption_service),
) -> ReservationResponse:
    row = service.reserve(
        rule_set_code=payload.rule_set_code,
        customer_id=payload.customer_id,
        rule_id=payload.rule_id,
        branch_id=payload.branch_id,
        quote_id=payload.quote_id,
        ttl_seconds=payload.ttl_seconds,
    )
    return RedemptionResponse.from_model(row)


# Registered before /{redemption_id} so literal "eligibility" never hits UUID path parsing.
@router.get(
    "/eligibility",
    response_model=RedemptionEligibilityResponse,
    summary="Check customer once-per-30-days promotion eligibility",
    description=(
        "Checks live RESERVED and CONFIRMED claims within the database 30-day window for "
        "a customer within a logical rule set."
    ),
)
def check_redemption_eligibility(
    customer_id: str = Query(..., min_length=1, max_length=128),
    rule_set_code: str = Query(default="default", min_length=1, max_length=64),
    rule_id: str | None = Query(default=None, min_length=1, max_length=128),
    include_reserved: bool = Query(default=True),
    redemption_service: RedemptionService = Depends(get_redemption_service),
) -> RedemptionEligibilityResponse:
    res = redemption_service.check_eligibility(
        rule_set_code=rule_set_code,
        customer_id=customer_id,
        rule_id=rule_id,
        include_reserved=include_reserved,
    )
    return RedemptionEligibilityResponse(
        rule_set_id=res.rule_set_id,
        rule_set_code=res.rule_set_code,
        customer_id=res.customer_id,
        rule_id=res.rule_id,
        eligible=res.eligible,
        active_redeemed_rule_ids=res.active_redeemed_rule_ids,
    )


@router.post(
    "/{redemption_id}/confirm",
    response_model=ConfirmationResponse,
    summary="Confirm a RESERVED promotion hold",
    description=(
        "Transitions a RESERVED claim to CONFIRMED strictly before database expires_at, "
        "optionally binding order_id once. Returns 409 CONFLICT on expiry or illegal state."
    ),
)
def confirm_redemption(
    redemption_id: UUID,
    payload: RedemptionConfirmRequest | None = Body(default=None),
    service: RedemptionService = Depends(get_redemption_service),
) -> ConfirmationResponse:
    row = service.confirm(
        redemption_id=redemption_id,
        order_id=payload.order_id if payload is not None else None,
    )
    return RedemptionResponse.from_model(row)


@router.post(
    "/{redemption_id}/release",
    response_model=ReleaseResponse,
    summary="Release an active RESERVED promotion hold",
    description="Transitions a RESERVED claim to RELEASED using database-controlled timestamps.",
)
def release_redemption(
    redemption_id: UUID,
    service: RedemptionService = Depends(get_redemption_service),
) -> ReleaseResponse:
    row = service.release(redemption_id=redemption_id)
    return RedemptionResponse.from_model(row)


@router.get(
    "/{redemption_id}",
    response_model=RedemptionResponse,
    summary="Retrieve promotion redemption state",
    description="Loads persisted state and database-authoritative timestamps for a redemption.",
)
def get_redemption(
    redemption_id: UUID,
    service: RedemptionService = Depends(get_redemption_service),
) -> RedemptionResponse:
    row = service.get_redemption(redemption_id)
    return RedemptionResponse.from_model(row)
