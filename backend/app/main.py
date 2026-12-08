"""FastAPI application entry point and lifecycle orchestration."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.api.errors import register_exception_handlers
from app.api.routes import (
    health_router,
    pricing_router,
    redemptions_router,
    rule_sets_router,
)
from app.core.config import Settings, settings
from app.db.sweeper import ReservationExpirationSweeper
from app.services import (
    PricingService,
    QuoteService,
    RedemptionService,
    RuleSetService,
    RuleSetSnapshotCache,
)

logger = logging.getLogger(__name__)


def _warm_snapshot_cache(snapshot_cache: RuleSetSnapshotCache) -> tuple[int, int]:
    """Preload active rule-set snapshots with graceful degraded-startup behavior."""
    summary = snapshot_cache.refresh_all()
    return len(summary.refreshed_rule_set_ids), len(summary.failed_rule_sets)


def create_app(
    *,
    settings_override: Settings | None = None,
    engine_override: Engine | None = None,
    session_factory_override: sessionmaker[Session] | None = None,
) -> FastAPI:
    """Construct and configure the PromoForge FastAPI application."""
    active_settings = settings_override or settings

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        owns_engine = engine_override is None and session_factory_override is None
        db_engine: Engine | None = None
        sweeper: ReservationExpirationSweeper | None = None
        sweeper_started = False

        try:
            if engine_override is not None:
                db_engine = engine_override
            elif session_factory_override is not None:
                db_engine = getattr(session_factory_override, "kw", {}).get("bind")
                if db_engine is None:
                    with session_factory_override() as _bind_probe:
                        bound = _bind_probe.get_bind()
                        if isinstance(bound, Engine):
                            db_engine = bound
            else:
                db_engine = create_engine(active_settings.database_url, pool_pre_ping=True)

            session_factory = (
                session_factory_override
                if session_factory_override is not None
                else sessionmaker(
                    autocommit=False,
                    autoflush=False,
                    expire_on_commit=False,
                    bind=db_engine,
                )
            )

            snapshot_cache = RuleSetSnapshotCache(
                session_factory,
                refresh_interval_seconds=active_settings.rule_cache_refresh_interval_seconds,
            )
            rule_set_service = RuleSetService(
                session_factory, snapshot_cache=snapshot_cache
            )
            pricing_service = PricingService(
                session_factory,
                snapshot_cache=snapshot_cache,
                default_max_nodes=active_settings.optimizer_search_budget,
                default_max_time_ms=active_settings.optimizer_max_time_ms,
            )
            quote_service = QuoteService(session_factory)
            redemption_service = RedemptionService(
                session_factory,
                default_ttl_seconds=active_settings.default_redemption_ttl_seconds,
            )

            if active_settings.sweeper_enabled:
                sweeper = ReservationExpirationSweeper(
                    session_factory,
                    interval_seconds=active_settings.sweeper_interval_seconds,
                )

            application.state.settings = active_settings
            application.state.engine = db_engine
            application.state.session_factory = session_factory
            application.state.snapshot_cache = snapshot_cache
            application.state.rule_set_service = rule_set_service
            application.state.pricing_service = pricing_service
            application.state.quote_service = quote_service
            application.state.redemption_service = redemption_service
            application.state.sweeper = sweeper
            application.state.startup_cache_warmed = False

            # Deliberate degraded-startup policy: warm active snapshots asynchronously; if DB is
            # temporarily unreachable at boot, keep API online so /health reports liveness cleanly
            # (/ready returns 503) and snapshots load on demand once DB becomes available.
            try:
                refreshed_count, failed_count = await asyncio.to_thread(
                    _warm_snapshot_cache, snapshot_cache
                )
                application.state.startup_cache_warmed = failed_count == 0
                logger.info(
                    "PromoForge cache warm-up completed (refreshed=%d, failed=%d)",
                    refreshed_count,
                    failed_count,
                )
            except Exception as exc:
                logger.warning(
                    "PromoForge degraded startup: snapshot cache warm-up failed (%s)",
                    type(exc).__name__,
                )

            if sweeper is not None:
                sweeper.start()
                sweeper_started = True

            logger.info(
                "PromoForge started (env=%s, sweeper_enabled=%s, cache_ttl_s=%.2f)",
                active_settings.app_env,
                active_settings.sweeper_enabled,
                active_settings.rule_cache_refresh_interval_seconds,
            )

            yield
        finally:
            if sweeper is not None and sweeper_started:
                try:
                    await sweeper.stop()
                except Exception as exc:  # pragma: no cover - defensive shutdown log
                    logger.warning(
                        "Error stopping reservation expiration sweeper: %s",
                        type(exc).__name__,
                    )
                finally:
                    application.state.sweeper = None
            else:
                application.state.sweeper = None

            if owns_engine and isinstance(db_engine, Engine):
                try:
                    await asyncio.to_thread(db_engine.dispose)
                finally:
                    if getattr(application.state, "engine", None) is db_engine:
                        application.state.engine = None

    application = FastAPI(
        title=active_settings.app_name,
        version="0.1.0",
        description=(
            "PromoForge — Exact Best-Price Promotion & Pricing Engine with Immutable "
            "Snapshot Versioning, Historical Quote Replay, and 30-Day Claim Locks."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )
    application.state.settings = active_settings
    application.state.engine = engine_override
    application.state.session_factory = session_factory_override

    register_exception_handlers(application)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=active_settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    prefix = active_settings.api_v1_prefix
    application.include_router(health_router, prefix=prefix)
    application.include_router(rule_sets_router, prefix=prefix)
    application.include_router(pricing_router, prefix=prefix)
    application.include_router(redemptions_router, prefix=prefix)
    return application


app = create_app()
