"""PostgreSQL 16 integration & 2-process concurrency tests for promotion_redemptions."""

from __future__ import annotations

import multiprocessing
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.config import settings
from app.core.exceptions import (
    RedemptionConflictError,
    ReservationExpiredError,
    ReservationStateError,
)
from app.db.models import PromotionRedemptionModel
from app.db.repositories import RedemptionRepository, RuleSetRepository
from app.db.sweeper import ReservationExpirationSweeper, run_expiration_sweep_once
from harness.concurrency.worker_redemptions import replica_worker_process


def _setup_ruleset(session: Session, suffix: str) -> tuple[uuid.UUID, uuid.UUID]:
    rs_repo = RuleSetRepository()
    rs = rs_repo.create_rule_set(
        session,
        code=f"red-{suffix}-{uuid.uuid4()}",
        name="Redemption Rule Set",
        currency="USD",
        draft_rules=[
            {
                "rule_id": "PROMO30",
                "name": "30-day offer",
                "rule_type": "fixed",
                "target_scope": "item",
                "targets": ["SKU-1"],
                "amount_minor": 300,
                "customer_eligibility": {"once_per_30_days": True},
            }
        ],
    )
    v = rs_repo.commit_version(session, rule_set_id=rs.id, publish=True)
    session.commit()
    return rs.id, v.id


def test_initial_insert_rejects_order_id_and_triggers_control_timestamps(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RedemptionRepository()
    cust = f"ts-cust-{uuid.uuid4()}"

    with pg_session_factory() as session:
        rs_id, ver_id = _setup_ruleset(session, "ts")

        # Safeguard 2: Initial INSERT with non-NULL order_id MUST be rejected by trigger
        with pytest.raises(DBAPIError, match="initial reservation cannot specify order_id"):
            with session.begin_nested():
                session.execute(
                    text(
                        """
                        INSERT INTO promotion_redemptions (
                            id, rule_set_id, rule_set_version_id, customer_id, rule_id,
                            order_id, status, ttl_seconds, window_days
                        )
                        VALUES (:id, :rs_id, :v_id, :c, 'PROMO30', 'EARLY-ORD', 'RESERVED', 60, 30)
                        """
                    ),
                    {"id": uuid.uuid4(), "rs_id": rs_id, "v_id": ver_id, "c": cust},
                )

        # Safeguard: Reserve ignores arbitrary timestamps and uses DB clock_timestamp(); order_id stays NULL
        hold = repo.reserve(
            session,
            rule_set_id=rs_id,
            rule_set_version_id=ver_id,
            customer_id=cust,
            rule_id="PROMO30",
            ttl_seconds=60,
        )
        session.commit()
        assert hold.order_id is None
        assert hold.status == "RESERVED"
        assert hold.effective_from == hold.reserved_at
        assert hold.active_until == hold.expires_at

        # Trigger overwrites manual timestamp attempts on CONFIRMED using DB v_now
        updated = session.scalar(
            text(
                """
                UPDATE promotion_redemptions
                SET status = 'CONFIRMED',
                    order_id = 'ORD-BOUND-1',
                    confirmed_at = TIMESTAMPTZ '1999-01-01 00:00:00+00',
                    effective_from = TIMESTAMPTZ '1999-01-01 00:00:00+00',
                    active_until = TIMESTAMPTZ '2099-01-01 00:00:00+00'
                WHERE id = :id
                RETURNING id
                """
            ),
            {"id": hold.id},
        )
        assert updated == hold.id
        session.commit()
        session.expire_all()
        confirmed = session.get(PromotionRedemptionModel, hold.id)
        assert confirmed is not None
        assert confirmed.confirmed_at is not None
        assert confirmed.confirmed_at.year >= datetime.now(timezone.utc).year
        assert confirmed.effective_from == confirmed.confirmed_at
        assert confirmed.order_id == "ORD-BOUND-1"

        # Terminal state CONFIRMED cannot transition again or accept another order_id change
        with pytest.raises(DBAPIError, match="terminal redemption state"):
            with session.begin_nested():
                session.execute(
                    text("UPDATE promotion_redemptions SET status = 'RELEASED' WHERE id = :id"),
                    {"id": hold.id},
                )
        with pytest.raises(DBAPIError, match="cannot be deleted"):
            with session.begin_nested():
                session.execute(
                    text("DELETE FROM promotion_redemptions WHERE id = :id"),
                    {"id": hold.id},
                )


def test_expiry_boundary_clock_timestamp_vs_stale_tx_and_safeguard_rollback(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RedemptionRepository()
    cust = f"exp-cust-{uuid.uuid4()}"

    with pg_session_factory() as session:
        rs_id, ver_id = _setup_ruleset(session, "exp")
        hold = repo.reserve(
            session,
            rule_set_id=rs_id,
            rule_set_version_id=ver_id,
            customer_id=cust,
            rule_id="PROMO30",
            ttl_seconds=1,
        )
        session.commit()

        # Begin a long checkout TX BEFORE expiry (now() frozen early), then sleep past TTL=1s
        session.execute(text("SELECT now()"))
        time.sleep(1.25)

        # Safeguard 1: confirm() detects expiry via DB clock_timestamp(), rolls back cleanly, expires in new TX, raises ReservationExpiredError
        with pytest.raises(ReservationExpiredError, match="ReservationExpired"):
            repo.confirm(
                session,
                redemption_id=hold.id,
                order_id="ORD-LATE",
                session_factory=pg_session_factory,
            )

        # Verify caller session is NOT aborted and can still issue SQL cleanly
        assert session.scalar(text("SELECT 1")) == 1
        refreshed = session.get(PromotionRedemptionModel, hold.id)
        assert refreshed is not None
        assert refreshed.status == "EXPIRED"
        assert refreshed.released_at is not None
        assert refreshed.order_id is None

        # Simulate trigger-raised expiry exception explicitly (bypassing WHERE expires_at > clock_timestamp())
        hold2 = repo.reserve(
            session,
            rule_set_id=rs_id,
            rule_set_version_id=ver_id,
            customer_id=cust,
            rule_id="PROMO30",
            ttl_seconds=1,
        )
        session.commit()
        time.sleep(1.25)

        with patch("app.db.repositories.redemptions.func.clock_timestamp", return_value=hold2.reserved_at):
            # Force WHERE clause to appear valid so trigger enforces clock_timestamp() expiry and throws DBAPIError!
            with pytest.raises(ReservationExpiredError, match="ReservationExpired"):
                repo.confirm(
                    session,
                    redemption_id=hold2.id,
                    order_id="ORD-TRIG-RACE",
                    session_factory=pg_session_factory,
                )

        assert session.scalar(text("SELECT 1")) == 1
        session.expire_all()
        refreshed2 = session.get(PromotionRedemptionModel, hold2.id)
        assert refreshed2 is not None
        assert refreshed2.status == "EXPIRED"


def test_release_abandonment_sweeper_skip_locked_and_failure_recovery(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RedemptionRepository()
    c1 = f"sweep-1-{uuid.uuid4()}"
    c2 = f"sweep-2-{uuid.uuid4()}"

    with pg_session_factory() as s_setup:
        rs_id, ver_id = _setup_ruleset(s_setup, "sweep")
        h1 = repo.reserve(
            s_setup, rule_set_id=rs_id, rule_set_version_id=ver_id, customer_id=c1, rule_id="PROMO30", ttl_seconds=1
        )
        h2 = repo.reserve(
            s_setup, rule_set_id=rs_id, rule_set_version_id=ver_id, customer_id=c2, rule_id="PROMO30", ttl_seconds=1
        )
        s_setup.commit()

        # Premature EXPIRED rejected by trigger before TTL elapses (use short-check vs longer TTL row)
        h3 = repo.reserve(
            s_setup, rule_set_id=rs_id, rule_set_version_id=ver_id, customer_id=f"rel-{uuid.uuid4()}", rule_id="PROMO30", ttl_seconds=60
        )
        s_setup.commit()
        with pytest.raises(DBAPIError, match="before expires_at"):
            with s_setup.begin_nested():
                s_setup.execute(
                    text("UPDATE promotion_redemptions SET status = 'EXPIRED' WHERE id = :id"),
                    {"id": h3.id},
                )
        released_h3 = repo.release(s_setup, redemption_id=h3.id)
        assert released_h3.status == "RELEASED"
        with pytest.raises(ReservationStateError):
            repo.release(s_setup, redemption_id=h3.id)
        s_setup.commit()

    time.sleep(1.25)

    # Lock h1 exclusively in s_lock while sweeper runs in parallel: SKIP LOCKED expires h2 without blocking on h1!
    with pg_session_factory() as s_lock:
        locked_row = s_lock.scalar(
            select(PromotionRedemptionModel)
            .where(PromotionRedemptionModel.id == h1.id)
            .with_for_update()
        )
        assert locked_row is not None

        swept = run_expiration_sweep_once(pg_session_factory, batch_size=500)
        assert swept >= 1

        s_lock.commit()

    with pg_session_factory() as s_check:
        row_h2 = s_check.get(PromotionRedemptionModel, h2.id)
        assert row_h2 is not None and row_h2.status == "EXPIRED"

        # Sweeper picks up h1 after lock releases cleanly
        sweeper = ReservationExpirationSweeper(pg_session_factory)
        assert sweeper.sweep_once() >= 1
        s_check.expire_all()
        row_h1 = s_check.get(PromotionRedemptionModel, h1.id)
        assert row_h1 is not None and row_h1.status == "EXPIRED"

        # Inline cleanup recovery: even if sweeper were off, fresh reserve succeeds cleanly after expiry
        h1_next = repo.reserve(
            s_check, rule_set_id=rs_id, rule_set_version_id=ver_id, customer_id=c1, rule_id="PROMO30", ttl_seconds=60
        )
        assert h1_next.status == "RESERVED"
        s_check.commit()


def test_cross_ruleset_isolation_and_cross_version_30d_persistence(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RedemptionRepository()
    rs_repo = RuleSetRepository()
    cust = f"iso-cust-{uuid.uuid4()}"

    with pg_session_factory() as session:
        rs_a_id, ver_a1_id = _setup_ruleset(session, "iso-a")
        rs_b_id, ver_b1_id = _setup_ruleset(session, "iso-b")

        # 1. Confirm PROMO30 in RuleSet A v1
        hold_a = repo.reserve(
            session, rule_set_id=rs_a_id, rule_set_version_id=ver_a1_id, customer_id=cust, rule_id="PROMO30", ttl_seconds=60
        )
        repo.confirm(session, redemption_id=hold_a.id, order_id="ORD-A1")
        session.commit()

        # 2. Same customer & local rule_id PROMO30 in SEPARATE RuleSet B does NOT conflict
        hold_b = repo.reserve(
            session, rule_set_id=rs_b_id, rule_set_version_id=ver_b1_id, customer_id=cust, rule_id="PROMO30", ttl_seconds=60
        )
        assert hold_b.status == "RESERVED"
        session.commit()

        # 3. Publish RuleSet A v2 containing PROMO30 -> 30-day limit PERSISTS across versions!
        ver_a2 = rs_repo.commit_version(session, rule_set_id=rs_a_id, publish=True)
        session.commit()
        with pytest.raises(RedemptionConflictError):
            repo.reserve(
                session, rule_set_id=rs_a_id, rule_set_version_id=ver_a2.id, customer_id=cust, rule_id="PROMO30", ttl_seconds=60
            )
        session.rollback()

        # 4. Direct GiST exclusion constraint blocks unguarded overlapping insert even without advisory lock
        with pytest.raises(IntegrityError, match="excl_redemption_30d_window"):
            with session.begin_nested():
                session.execute(
                    text(
                        """
                        INSERT INTO promotion_redemptions (
                            id, rule_set_id, rule_set_version_id, customer_id, rule_id,
                            status, ttl_seconds, window_days
                        )
                        VALUES (:id, :rs_id, :v_id, :c, 'PROMO30', 'RESERVED', 60, 30)
                        """
                    ),
                    {"id": uuid.uuid4(), "rs_id": rs_a_id, "v_id": ver_a2.id, "c": cust},
                )


def _worker_into_queue(
    args: tuple[str, str, str, str, str, int, object],
    out_q: object,
) -> None:
    out_q.put(replica_worker_process(args))  # type: ignore[attr-defined]


def test_two_process_200_concurrent_redemptions_exactly_one_succeeds(
    pg_session_factory: sessionmaker[Session],
) -> None:
    """Aptos P3 DoD: 200 concurrent redemptions across two independent processes -> 1 wins."""
    cust = f"conc-200-{uuid.uuid4()}"
    with pg_session_factory() as session:
        rs_id, ver_id = _setup_ruleset(session, "conc200")

    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    out_q = ctx.Queue()
    worker_args = (
        settings.database_url,
        str(rs_id),
        str(ver_id),
        cust,
        "PROMO30",
        100,
        barrier,
    )

    procs = [
        ctx.Process(target=_worker_into_queue, args=(worker_args, out_q))
        for _ in range(2)
    ]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
        assert p.exitcode == 0

    results = [out_q.get(timeout=5) for _ in range(2)]

    total_confirmed = sum(r["confirmed"] for r in results)
    total_conflict = sum(r["conflict"] for r in results)
    total_attempted = sum(r["total"] for r in results)

    assert total_attempted == 200
    assert total_confirmed == 1
    assert total_conflict == 199

    with pg_session_factory() as session:
        confirmed_count = session.scalar(
            select(func.count(PromotionRedemptionModel.id)).where(
                PromotionRedemptionModel.rule_set_id == rs_id,
                PromotionRedemptionModel.customer_id == cust,
                PromotionRedemptionModel.rule_id == "PROMO30",
                PromotionRedemptionModel.status == "CONFIRMED",
            )
        )
        blocking_count = session.scalar(
            select(func.count(PromotionRedemptionModel.id)).where(
                PromotionRedemptionModel.rule_set_id == rs_id,
                PromotionRedemptionModel.customer_id == cust,
                PromotionRedemptionModel.rule_id == "PROMO30",
                PromotionRedemptionModel.status.in_(("RESERVED", "CONFIRMED")),
            )
        )
        assert confirmed_count == 1
        assert blocking_count == 1
