"""Health check endpoint with lightweight database connectivity status."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.db.session import engine as default_engine

logger = logging.getLogger(__name__)

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Structured liveness and readiness status payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: str
    service: str
    environment: str
    database: Literal["ok", "unavailable"]
    sweeper_enabled: bool
    sweeper_running: bool
    cached_rule_sets: int


def _count_cached_rule_sets(cache: object | None) -> int:
    if cache is None:
        return 0
    state_lock = getattr(cache, "_state_lock", None)
    by_id = getattr(cache, "_by_id", None)
    if state_lock is not None and isinstance(by_id, dict):
        with state_lock:
            return len(getattr(cache, "_by_id", {}))
    return 0


def _build_health_payload(request: Request) -> HealthResponse:
    active_settings = getattr(request.app.state, "settings", settings)
    db_engine = getattr(request.app.state, "engine", None) or default_engine
    db_status: Literal["ok", "unavailable"] = "ok"
    try:
        with db_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.warning("Database health probe failed: %s", type(exc).__name__)
        db_status = "unavailable"
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.warning("Unexpected database probe failure: %s", type(exc).__name__)
        db_status = "unavailable"

    sweeper = getattr(request.app.state, "sweeper", None)
    sweeper_task = getattr(sweeper, "_task", None) if sweeper is not None else None
    sweeper_running = sweeper_task is not None and not sweeper_task.done()
    cache = getattr(request.app.state, "snapshot_cache", None)

    return HealthResponse(
        status="ok",
        service=active_settings.app_name,
        environment=active_settings.app_env,
        database=db_status,
        sweeper_enabled=active_settings.sweeper_enabled,
        sweeper_running=sweeper_running,
        cached_rule_sets=_count_cached_rule_sets(cache),
    )


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Service liveness and lightweight database status",
    description=(
        "Returns application liveness status (`status: 'ok'`), lightweight PostgreSQL "
        "connectivity, expiration sweeper state, and cached rule-set count without exposing secrets."
    ),
)
def health_check(request: Request) -> HealthResponse:
    """Return service liveness status while preserving lightweight DB visibility."""
    return _build_health_payload(request)


@router.get(
    "/ready",
    response_model=HealthResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": HealthResponse,
            "description": "Application is not ready because PostgreSQL is unavailable.",
        }
    },
    summary="Service readiness probe",
    description=(
        "Verifies live PostgreSQL connectivity (`SELECT 1`). Returns 200 OK when ready "
        "and 503 Service Unavailable with sanitized details when PostgreSQL is unavailable."
    ),
)
def readiness_check(request: Request) -> HealthResponse | JSONResponse:
    """Return strict readiness status (200 when DB reachable, 503 otherwise)."""
    payload = _build_health_payload(request)
    if payload.database != "ok":
        unavailable = payload.model_copy(update={"status": "unavailable"})
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=unavailable.model_dump(mode="json"),
        )
    return payload
