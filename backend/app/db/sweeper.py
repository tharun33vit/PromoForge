"""Periodic background cleanup runner for expired promotion reservations."""

from __future__ import annotations

import asyncio
import logging
from typing import Callable

from sqlalchemy.orm import Session, sessionmaker

from app.db.repositories.redemptions import RedemptionRepository
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)


def run_expiration_sweep_once(
    session_factory: sessionmaker[Session] = SessionLocal,
    *,
    batch_size: int = 500,
    repo: RedemptionRepository | None = None,
) -> int:
    """Execute one transactional SKIP LOCKED expiration sweep batch.

    Returns the number of stale RESERVED rows transitioned to EXPIRED.
    Rolls back cleanly on any database failure so failures are safe and retryable.
    """
    redemption_repo = repo or RedemptionRepository()
    session = session_factory()
    try:
        expired_count = redemption_repo.sweep_expired_reservations(
            session, batch_size=batch_size
        )
        session.commit()
        return expired_count
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


class ReservationExpirationSweeper:
    """Resilient async periodic sweeper for abandoned RESERVED redemption holds."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] = SessionLocal,
        *,
        interval_seconds: float = 60.0,
        batch_size: int = 500,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0")
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        self._session_factory = session_factory
        self._interval_seconds = interval_seconds
        self._batch_size = batch_size
        self._on_error = on_error
        self._stop_event: asyncio.Event | None = None
        self._task: asyncio.Task[None] | None = None

    def sweep_once(self) -> int:
        """Run one synchronous sweep batch; catches no exceptions (for explicit callers/tests)."""
        return run_expiration_sweep_once(
            self._session_factory,
            batch_size=self._batch_size,
        )

    async def run_forever(self) -> None:
        """Loop executing periodic sweeps until stop() is requested."""
        stop_event = self._stop_event or asyncio.Event()
        self._stop_event = stop_event
        while not stop_event.is_set():
            try:
                expired_count = await asyncio.to_thread(self.sweep_once)
                if expired_count > 0:
                    logger.info(
                        "Expiration sweep expired %d stale promotion reservation(s)",
                        expired_count,
                    )
            except Exception as exc:
                logger.warning("Expiration sweep tick failed cleanly: %s", exc)
                if self._on_error is not None:
                    self._on_error(exc)
            try:
                await asyncio.wait_for(
                    stop_event.wait(), timeout=self._interval_seconds
                )
            except TimeoutError:
                continue

    def start(self) -> None:
        """Start the background asyncio task if not already running."""
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self.run_forever())

    async def stop(self) -> None:
        """Signal shutdown and await clean termination."""
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            try:
                await self._task
            finally:
                self._task = None
