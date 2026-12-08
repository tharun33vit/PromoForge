"""Pricing calculation, immutable quote retrieval, and historical replay endpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends

from app.api.dependencies import (
    COMMON_ERROR_RESPONSES,
    get_pricing_service,
    get_quote_service,
)
from app.api.schemas.quotes import (
    PersistedQuoteResponse,
    PricingQuoteRequest,
    PricingQuoteResponse,
    QuoteReplayResponse,
)
from app.services import PricingService, QuoteService

router = APIRouter(prefix="/pricing", tags=["pricing"], responses=COMMON_ERROR_RESPONSES)


@router.post(
    "/quote",
    response_model=PricingQuoteResponse,
    summary="Compute and persist optimal pricing quote",
    description=(
        "Pins one immutable active rule-set snapshot, evaluates customer 30-day eligibility "
        "before releasing database connections, executes exact best-price optimization, and "
        "persists the immutable quote record with line-level allocation and trace."
    ),
)
def create_pricing_quote(
    payload: PricingQuoteRequest,
    service: PricingService = Depends(get_pricing_service),
) -> PricingQuoteResponse:
    result = service.price_cart(
        cart=payload.cart,
        customer_id=payload.customer.customer_id,
        branch_id=payload.customer.branch_id,
        monthly_visit_count=payload.customer.monthly_visit_count,
        rule_set_code=payload.rule_set_code,
        evaluated_at=payload.evaluated_at,
        max_nodes=payload.max_nodes,
        max_time_ms=payload.max_time_ms,
        enable_decomposition=payload.enable_decomposition,
    )
    return PricingQuoteResponse.from_domain_and_model(
        quote_row=result.quote_row,
        rule_set_code=result.rule_set_code,
        quote=result.quote,
    )


@router.get(
    "/quotes/{quote_id}",
    response_model=PersistedQuoteResponse,
    summary="Retrieve immutable persisted pricing quote",
    description=(
        "Loads an immutable historical quote record by quote_id, verifying ruleset version "
        "SHA-256 integrity and stored quote conservation without recomputing against a newer "
        "active ruleset."
    ),
)
def get_persisted_quote(
    quote_id: UUID,
    service: QuoteService = Depends(get_quote_service),
) -> PersistedQuoteResponse:
    retrieved = service.get_quote(quote_id)
    return PersistedQuoteResponse.from_model(retrieved.quote_row)


@router.get(
    "/quotes/{quote_id}/replay",
    response_model=QuoteReplayResponse,
    summary="Verify and replay immutable historical quote",
    description=(
        "Verifies historical snapshot integrity and deterministically recomputes against the "
        "original rule-set version when engine identity and termination mode allow exact replay."
    ),
)
def replay_persisted_quote(
    quote_id: UUID,
    service: QuoteService = Depends(get_quote_service),
) -> QuoteReplayResponse:
    verification = service.replay_quote(quote_id)
    return QuoteReplayResponse.from_replay_result(verification)
