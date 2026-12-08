"""Consistent JSON error envelope and global FastAPI exception handlers."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import (
    DataError,
    DisconnectionError,
    IntegrityError,
    OperationalError,
    SQLAlchemyError,
    TimeoutError as SQLAlchemyTimeoutError,
)

from app.core.exceptions import (
    AllocationError,
    CartValidationError,
    ConflictError,
    CurrencyMismatchError,
    DraftRevisionConflictError,
    MoneyError,
    NotFoundError,
    PromoForgeError,
    RedemptionConflictError,
    RefundValidationError,
    ReplayVerificationError,
    ReservationExpiredError,
    ReservationStateError,
    RuleValidationError,
    SnapshotIntegrityError,
)

logger = logging.getLogger(__name__)


class ErrorDetail(BaseModel):
    """Machine-readable API error detail."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    message: str
    details: Any = None


class ErrorResponse(BaseModel):
    """Uniform API JSON error envelope."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    error: ErrorDetail


def error_json_response(
    *,
    status_code: int,
    code: str,
    message: str,
    details: Any = None,
) -> JSONResponse:
    """Serialize an ErrorResponse with the given HTTP status code."""
    payload = ErrorResponse(
        error=ErrorDetail(code=code, message=message, details=details)
    )
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


# Ordered most-specific subclass first
_DOMAIN_EXCEPTION_MAP: tuple[tuple[type[PromoForgeError], int, str], ...] = (
    (
        CurrencyMismatchError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "CURRENCY_MISMATCH",
    ),
    (
        MoneyError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "INVALID_MONETARY_VALUE",
    ),
    (
        AllocationError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "ALLOCATION_ERROR",
    ),
    (
        RefundValidationError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "REFUND_VALIDATION_ERROR",
    ),
    (
        CartValidationError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "INVALID_CART",
    ),
    (
        RuleValidationError,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        "INVALID_RULE_DEFINITION",
    ),
    (NotFoundError, status.HTTP_404_NOT_FOUND, "NOT_FOUND"),
    (
        DraftRevisionConflictError,
        status.HTTP_409_CONFLICT,
        "DRAFT_REVISION_CONFLICT",
    ),
    (
        RedemptionConflictError,
        status.HTTP_409_CONFLICT,
        "ALREADY_REDEEMED_30D",
    ),
    (
        ReservationExpiredError,
        status.HTTP_409_CONFLICT,
        "RESERVATION_EXPIRED",
    ),
    (
        ReservationStateError,
        status.HTTP_409_CONFLICT,
        "INVALID_RESERVATION_STATE",
    ),
    (ConflictError, status.HTTP_409_CONFLICT, "CONFLICT"),
    (
        SnapshotIntegrityError,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "SNAPSHOT_INTEGRITY_ERROR",
    ),
    (
        ReplayVerificationError,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        "REPLAY_DIVERGENCE",
    ),
)

_SAFE_INTERNAL_MESSAGES: dict[str, str] = {
    "SNAPSHOT_INTEGRITY_ERROR": "Stored rule-set or quote snapshot failed integrity verification.",
    "REPLAY_DIVERGENCE": "Deterministic historical replay diverged from stored quote snapshot.",
}


def map_promoforge_exception(exc: PromoForgeError) -> tuple[int, str, str]:
    """Resolve HTTP status, stable code, and safe public message for a PromoForgeError."""
    for exc_type, http_status, err_code in _DOMAIN_EXCEPTION_MAP:
        if isinstance(exc, exc_type):
            if http_status >= 500:
                return http_status, err_code, _SAFE_INTERNAL_MESSAGES[err_code]
            msg = str(exc).strip() or err_code.replace("_", " ").capitalize() + "."
            return http_status, err_code, msg
    msg = str(exc).strip() or "Invalid domain operation."
    return status.HTTP_400_BAD_REQUEST, "DOMAIN_ERROR", msg


def _sanitize_validation_errors(exc: RequestValidationError) -> list[dict[str, Any]]:
    """Strip raw request input/ctx objects from validation details to avoid leaks or JSON errors."""
    cleaned: list[dict[str, Any]] = []
    for err in exc.errors():
        cleaned.append(
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "Invalid value")),
                "type": str(err.get("type", "value_error")),
            }
        )
    return cleaned


def _pgcode_from_sqlalchemy(exc: SQLAlchemyError) -> str | None:
    orig = getattr(exc, "orig", None)
    pgcode = getattr(orig, "pgcode", None)
    return str(pgcode) if pgcode is not None else None


async def handle_promoforge_error(
    _request: Request, exc: PromoForgeError
) -> JSONResponse:
    http_status, code, message = map_promoforge_exception(exc)
    if http_status >= 500:
        logger.exception("Internal domain integrity failure [%s]: %s", code, exc)
    return error_json_response(status_code=http_status, code=code, message=message)


async def handle_validation_error(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    return error_json_response(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        code="VALIDATION_ERROR",
        message="Request validation failed.",
        details=_sanitize_validation_errors(exc),
    )


async def handle_sqlalchemy_error(
    _request: Request, exc: SQLAlchemyError
) -> JSONResponse:
    """Classify database errors without exposing raw SQL, credentials, or internal traces."""
    if isinstance(exc, IntegrityError):
        pgcode = _pgcode_from_sqlalchemy(exc)
        if pgcode in ("23505", "23P01"):
            logger.warning("Database uniqueness/exclusion conflict (pgcode=%s)", pgcode)
            return error_json_response(
                status_code=status.HTTP_409_CONFLICT,
                code="DATABASE_CONFLICT",
                message="Request conflicts with existing persisted state.",
            )
        if pgcode in ("23502", "23503", "23514"):
            logger.warning("Database constraint violation (pgcode=%s)", pgcode)
            return error_json_response(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                code="DATABASE_CONSTRAINT_VIOLATION",
                message="Request violates data integrity constraints.",
            )
        logger.warning("Unhandled database integrity violation (pgcode=%s)", pgcode)
        return error_json_response(
            status_code=status.HTTP_409_CONFLICT,
            code="DATABASE_CONSTRAINT_VIOLATION",
            message="Request violates persistence integrity rules.",
        )

    if isinstance(exc, DataError):
        logger.warning("Database data format/range error: %s", type(exc).__name__)
        return error_json_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="INVALID_DATABASE_VALUE",
            message="Supplied value is out of range or invalid for storage.",
        )

    if isinstance(exc, (OperationalError, DisconnectionError, SQLAlchemyTimeoutError)):
        logger.exception("Database availability/connection failure: %s", exc)
        return error_json_response(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            code="DATABASE_UNAVAILABLE",
            message="Database service is temporarily unavailable.",
        )

    logger.exception("Unexpected SQLAlchemy error [%s]: %s", type(exc).__name__, exc)
    return error_json_response(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        code="INTERNAL_DATABASE_ERROR",
        message="An unexpected database error occurred.",
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Attach all global PromoForge exception handlers to a FastAPI instance."""
    app.add_exception_handler(PromoForgeError, handle_promoforge_error)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, handle_validation_error)  # type: ignore[arg-type]
    app.add_exception_handler(SQLAlchemyError, handle_sqlalchemy_error)  # type: ignore[arg-type]
