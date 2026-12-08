"""FastAPI dependency injection providers and shared OpenAPI response definitions."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Path, Request, status
from pydantic import AfterValidator
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.errors import ErrorResponse
from app.core.config import Settings
from app.services import (
    PricingService,
    QuoteService,
    RedemptionService,
    RuleSetService,
    RuleSetSnapshotCache,
)

COMMON_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {
        "model": ErrorResponse,
        "description": "Requested resource does not exist.",
    },
    status.HTTP_409_CONFLICT: {
        "model": ErrorResponse,
        "description": "Concurrency conflict, duplicate 30-day claim, or invalid reservation state.",
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": ErrorResponse,
        "description": "Request schema or domain constraint validation failed.",
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        "model": ErrorResponse,
        "description": "Internal persistence integrity or unexpected server failure.",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ErrorResponse,
        "description": "Database dependency is temporarily unavailable.",
    },
}


def _clean_rule_set_code_path(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("rule_set_code must be a non-empty string")
    return cleaned


RuleSetCodePath = Annotated[
    str,
    Path(..., min_length=1, max_length=64),
    AfterValidator(_clean_rule_set_code_path),
]


def get_app_settings(request: Request) -> Settings:
    """Return validated Settings attached to the FastAPI application."""
    return request.app.state.settings  # type: ignore[no-any-return]


def get_db_engine(request: Request) -> Engine | None:
    """Return the application SQLAlchemy Engine when initialized."""
    return getattr(request.app.state, "engine", None)


def get_session_factory(request: Request) -> sessionmaker[Session]:
    """Return the application-scoped sessionmaker factory."""
    return request.app.state.session_factory  # type: ignore[no-any-return]


def get_snapshot_cache(request: Request) -> RuleSetSnapshotCache:
    """Return the application-scoped thread-safe snapshot cache."""
    return request.app.state.snapshot_cache  # type: ignore[no-any-return]


def get_rule_set_service(request: Request) -> RuleSetService:
    """Return the application-scoped RuleSetService."""
    return request.app.state.rule_set_service  # type: ignore[no-any-return]


def get_pricing_service(request: Request) -> PricingService:
    """Return the application-scoped PricingService."""
    return request.app.state.pricing_service  # type: ignore[no-any-return]


def get_quote_service(request: Request) -> QuoteService:
    """Return the application-scoped QuoteService."""
    return request.app.state.quote_service  # type: ignore[no-any-return]


def get_redemption_service(request: Request) -> RedemptionService:
    """Return the application-scoped RedemptionService."""
    return request.app.state.redemption_service  # type: ignore[no-any-return]
