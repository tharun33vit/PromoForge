"""Worker entrypoint for two-process 200-concurrent redemption verification.

CRITICAL: Runs in two separate OS processes (via multiprocessing spawn) so each
replica owns an isolated Python interpreter and PostgreSQL connection pool.
"""

from __future__ import annotations

import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import RedemptionConflictError
from app.db.repositories import RedemptionRepository


def replica_worker_process(args: tuple[str, str, str, str, str, int, Any]) -> dict[str, int]:
    """Run ``n_requests`` concurrent reserve+confirm attempts against PostgreSQL."""
    (
        database_url,
        rule_set_id_str,
        version_id_str,
        customer_id,
        rule_id,
        n_requests,
        barrier,
    ) = args

    rs_id = uuid.UUID(rule_set_id_str)
    ver_id = uuid.UUID(version_id_str)

    engine = create_engine(
        database_url,
        pool_size=25,
        max_overflow=30,
        pool_pre_ping=True,
    )
    session_factory = sessionmaker(
        autocommit=False, autoflush=False, expire_on_commit=False, bind=engine
    )
    repo = RedemptionRepository()

    barrier.wait(timeout=30)

    def _single_attempt(idx: int) -> str:
        session = session_factory()
        try:
            res = repo.reserve(
                session,
                rule_set_id=rs_id,
                rule_set_version_id=ver_id,
                customer_id=customer_id,
                rule_id=rule_id,
                branch_id=f"branch-{idx % 10}",
                ttl_seconds=60,
            )
            session.commit()
        except RedemptionConflictError:
            session.rollback()
            return "conflict"
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

        confirm_session = session_factory()
        try:
            repo.confirm(
                confirm_session,
                redemption_id=res.id,
                order_id=f"ORD-{idx}",
                session_factory=session_factory,
            )
            confirm_session.commit()
            return "confirmed"
        except Exception:
            confirm_session.rollback()
            raise
        finally:
            confirm_session.close()

    try:
        with ThreadPoolExecutor(max_workers=25) as pool:
            outcomes = list(pool.map(_single_attempt, range(n_requests)))
    finally:
        engine.dispose()

    return {
        "confirmed": outcomes.count("confirmed"),
        "conflict": outcomes.count("conflict"),
        "total": len(outcomes),
    }
