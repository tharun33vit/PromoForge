"""Concurrency-safe repository for once-per-30-days promotion redemptions."""

from __future__ import annotations

import uuid

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import (
    CartValidationError,
    NotFoundError,
    RedemptionConflictError,
    ReservationExpiredError,
    ReservationStateError,
    RuleValidationError,
)
from app.db.models import PromotionRedemptionModel


def _acquire_redemption_advisory_lock(
    session: Session,
    *,
    rule_set_id: uuid.UUID,
    customer_id: str,
    rule_id: str,
) -> None:
    lock_key = f"{rule_set_id}|{customer_id}|{rule_id}"
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": lock_key},
    )


def _expire_stale_for_key(
    session: Session,
    *,
    rule_set_id: uuid.UUID,
    customer_id: str,
    rule_id: str,
) -> int:
    stmt = (
        update(PromotionRedemptionModel)
        .where(
            PromotionRedemptionModel.rule_set_id == rule_set_id,
            PromotionRedemptionModel.customer_id == customer_id,
            PromotionRedemptionModel.rule_id == rule_id,
            PromotionRedemptionModel.status == "RESERVED",
            PromotionRedemptionModel.expires_at <= func.clock_timestamp(),
        )
        .values(status="EXPIRED")
    )
    res = session.execute(stmt)
    return int(res.rowcount or 0)


class RedemptionRepository:
    """Transactional lifecycle manager for 30-day promotion reservation claims."""

    def get_redemption(
        self,
        session: Session,
        redemption_id: uuid.UUID,
    ) -> PromotionRedemptionModel:
        row = session.get(PromotionRedemptionModel, redemption_id)
        if row is None:
            raise NotFoundError(f"PromotionRedemption {redemption_id} not found")
        return row

    def reserve(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        rule_set_version_id: uuid.UUID,
        customer_id: str,
        rule_id: str,
        branch_id: str | None = None,
        quote_id: uuid.UUID | None = None,
        ttl_seconds: int = 900,
        window_days: int = 30,
        redemption_id: uuid.UUID | None = None,
    ) -> PromotionRedemptionModel:
        cleaned_customer = customer_id.strip() if isinstance(customer_id, str) else ""
        cleaned_rule = rule_id.strip() if isinstance(rule_id, str) else ""
        if not cleaned_customer:
            raise CartValidationError("customer_id must be a non-empty string")
        if not cleaned_rule:
            raise RuleValidationError("rule_id must be a non-empty string")
        if branch_id is not None and (not isinstance(branch_id, str) or not branch_id.strip()):
            raise CartValidationError("branch_id must be a non-empty string when provided")
        if (
            isinstance(ttl_seconds, bool)
            or isinstance(window_days, bool)
            or ttl_seconds < 1
            or window_days < 1
        ):
            raise RuleValidationError("ttl_seconds and window_days must be >= 1")

        # 1. Serialize per (rule_set_id, customer_id, rule_id)
        _acquire_redemption_advisory_lock(
            session,
            rule_set_id=rule_set_id,
            customer_id=cleaned_customer,
            rule_id=cleaned_rule,
        )

        # 2. Inline lazy expiry of any stale abandoned holds under DB wall clock
        _expire_stale_for_key(
            session,
            rule_set_id=rule_set_id,
            customer_id=cleaned_customer,
            rule_id=cleaned_rule,
        )

        # 3. Check for any live reservation or active 30-day confirmation
        db_now = func.clock_timestamp()
        blocking = session.scalar(
            select(PromotionRedemptionModel.id)
            .where(
                PromotionRedemptionModel.rule_set_id == rule_set_id,
                PromotionRedemptionModel.customer_id == cleaned_customer,
                PromotionRedemptionModel.rule_id == cleaned_rule,
                or_(
                    (PromotionRedemptionModel.status == "RESERVED")
                    & (PromotionRedemptionModel.expires_at > db_now),
                    (PromotionRedemptionModel.status == "CONFIRMED")
                    & (PromotionRedemptionModel.active_until > db_now),
                ),
            )
            .limit(1)
        )
        if blocking is not None:
            raise RedemptionConflictError(
                f"Promotion {cleaned_rule!r} already reserved or redeemed within {window_days}d window"
            )

        # 4. Insert initial RESERVED hold (BEFORE INSERT trigger sets all DB timestamps; order_id must remain NULL)
        row = PromotionRedemptionModel(
            id=redemption_id or uuid.uuid4(),
            rule_set_id=rule_set_id,
            rule_set_version_id=rule_set_version_id,
            quote_id=quote_id,
            customer_id=cleaned_customer,
            rule_id=cleaned_rule,
            branch_id=branch_id.strip() if branch_id is not None else None,
            order_id=None,
            status="RESERVED",
            ttl_seconds=ttl_seconds,
            window_days=window_days,
        )
        try:
            with session.begin_nested():
                session.add(row)
                session.flush()
        except IntegrityError as exc:
            # Defense-in-depth GiST exclusion backstop (excl_redemption_30d_window)
            if "excl_redemption_30d_window" in str(exc):
                raise RedemptionConflictError(
                    f"Promotion {cleaned_rule!r} overlaps active reservation or 30d window"
                ) from exc
            raise
        session.refresh(row)
        return row

    def confirm(
        self,
        session: Session,
        *,
        redemption_id: uuid.UUID,
        order_id: str | None = None,
        session_factory: sessionmaker[Session] | None = None,
    ) -> PromotionRedemptionModel:
        """Confirm a RESERVED hold strictly before DB expires_at.

        Safeguard: If confirmation fails due to expiry (0 updated rows or trigger-raised
        expiry exception), rolls back cleanly before expiring the stale row in a separate
        fresh transaction, never issuing SQL in an aborted PostgreSQL transaction.
        """
        if order_id is not None and (not isinstance(order_id, str) or not order_id.strip()):
            raise CartValidationError("order_id cannot be blank when provided")
        cleaned_order_id = order_id.strip() if order_id is not None else None

        existing = session.get(PromotionRedemptionModel, redemption_id)
        if existing is None:
            raise NotFoundError(f"PromotionRedemption {redemption_id} not found")

        rs_id = existing.rule_set_id
        cust_id = existing.customer_id
        r_id = existing.rule_id

        _acquire_redemption_advisory_lock(
            session, rule_set_id=rs_id, customer_id=cust_id, rule_id=r_id
        )

        values: dict[str, object] = {"status": "CONFIRMED"}
        if cleaned_order_id is not None and existing.order_id is None:
            values["order_id"] = cleaned_order_id

        stmt = (
            update(PromotionRedemptionModel)
            .where(
                PromotionRedemptionModel.id == redemption_id,
                PromotionRedemptionModel.status == "RESERVED",
                PromotionRedemptionModel.expires_at > func.clock_timestamp(),
            )
            .values(**values)
            .returning(PromotionRedemptionModel)
        )

        updated: PromotionRedemptionModel | None = None
        trigger_failed = False
        try:
            with session.begin_nested():
                updated = session.scalar(stmt)
        except DBAPIError:
            # Savepoint rolled back; treat trigger expiry/boundary failure safely via full rollback below
            trigger_failed = True

        if updated is not None:
            session.refresh(updated)
            return updated

        # Always roll back cleanly before issuing any follow-up SQL (separate expiration tx)
        session.rollback()

        if session_factory is not None:
            with session_factory() as cleanup_session:
                final_status = self._expire_stale_and_read_status(
                    cleanup_session,
                    redemption_id=redemption_id,
                    rule_set_id=rs_id,
                    customer_id=cust_id,
                    rule_id=r_id,
                )
                cleanup_session.commit()
        elif isinstance(session.get_bind(), Engine):
            with Session(bind=session.get_bind(), expire_on_commit=False) as cleanup_session:
                final_status = self._expire_stale_and_read_status(
                    cleanup_session,
                    redemption_id=redemption_id,
                    rule_set_id=rs_id,
                    customer_id=cust_id,
                    rule_id=r_id,
                )
                cleanup_session.commit()
        else:
            final_status = self._expire_stale_and_read_status(
                session,
                redemption_id=redemption_id,
                rule_set_id=rs_id,
                customer_id=cust_id,
                rule_id=r_id,
            )
            session.commit()

        if final_status == "EXPIRED" or (trigger_failed and final_status == "RESERVED"):
            raise ReservationExpiredError("409 ReservationExpired")
        raise ReservationStateError(
            f"Reservation {redemption_id} cannot be confirmed from state {final_status}"
        )

    def _expire_stale_and_read_status(
        self,
        cleanup_session: Session,
        *,
        redemption_id: uuid.UUID,
        rule_set_id: uuid.UUID,
        customer_id: str,
        rule_id: str,
    ) -> str:
        _acquire_redemption_advisory_lock(
            cleanup_session,
            rule_set_id=rule_set_id,
            customer_id=customer_id,
            rule_id=rule_id,
        )
        cleanup_session.execute(
            update(PromotionRedemptionModel)
            .where(
                PromotionRedemptionModel.id == redemption_id,
                PromotionRedemptionModel.status == "RESERVED",
                PromotionRedemptionModel.expires_at <= text("clock_timestamp()"),
            )
            .values(status="EXPIRED")
        )
        row = cleanup_session.get(PromotionRedemptionModel, redemption_id)
        if row is None:
            raise NotFoundError(f"PromotionRedemption {redemption_id} not found")
        return row.status

    def release(
        self,
        session: Session,
        *,
        redemption_id: uuid.UUID,
    ) -> PromotionRedemptionModel:
        existing = session.get(PromotionRedemptionModel, redemption_id)
        if existing is None:
            raise NotFoundError(f"PromotionRedemption {redemption_id} not found")

        _acquire_redemption_advisory_lock(
            session,
            rule_set_id=existing.rule_set_id,
            customer_id=existing.customer_id,
            rule_id=existing.rule_id,
        )
        stmt = (
            update(PromotionRedemptionModel)
            .where(
                PromotionRedemptionModel.id == redemption_id,
                PromotionRedemptionModel.status == "RESERVED",
            )
            .values(status="RELEASED")
            .returning(PromotionRedemptionModel)
        )
        released = session.scalar(stmt)
        if released is None:
            refreshed = session.get(PromotionRedemptionModel, redemption_id)
            state = refreshed.status if refreshed is not None else "UNKNOWN"
            raise ReservationStateError(
                f"Reservation {redemption_id} cannot be released from state {state}"
            )
        session.refresh(released)
        return released

    def list_active_redeemed_rule_ids(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        customer_id: str,
        include_reserved: bool = True,
    ) -> frozenset[str]:
        db_now = func.clock_timestamp()
        cond = (PromotionRedemptionModel.status == "CONFIRMED") & (
            PromotionRedemptionModel.active_until > db_now
        )
        if include_reserved:
            cond = cond | (
                (PromotionRedemptionModel.status == "RESERVED")
                & (PromotionRedemptionModel.expires_at > db_now)
            )
        stmt = (
            select(PromotionRedemptionModel.rule_id)
            .where(
                PromotionRedemptionModel.rule_set_id == rule_set_id,
                PromotionRedemptionModel.customer_id == customer_id.strip(),
                cond,
            )
            .distinct()
        )
        return frozenset(session.scalars(stmt).all())

    def sweep_expired_reservations(
        self,
        session: Session,
        *,
        batch_size: int = 500,
    ) -> int:
        """Expire dormant RESERVED holds safely using SKIP LOCKED without blocking checkout."""
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        stmt = text(
            """
            WITH stale AS (
                SELECT id
                FROM promotion_redemptions
                WHERE status = 'RESERVED'
                  AND expires_at <= clock_timestamp()
                ORDER BY expires_at ASC
                LIMIT :batch_size
                FOR UPDATE SKIP LOCKED
            )
            UPDATE promotion_redemptions pr
            SET status = 'EXPIRED'
            FROM stale
            WHERE pr.id = stale.id
              AND pr.status = 'RESERVED'
              AND pr.expires_at <= clock_timestamp()
            """
        )
        res = session.execute(stmt, {"batch_size": batch_size})
        return int(res.rowcount or 0)
