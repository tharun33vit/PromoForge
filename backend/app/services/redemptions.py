"""Application service orchestrating 30-day promotion reservations, confirmations, and releases."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.exceptions import (
    CartValidationError,
    NotFoundError,
    RuleValidationError,
)
from app.db.models import PromotionRedemptionModel
from app.db.repositories.quotes import QuoteRepository
from app.db.repositories.redemptions import RedemptionRepository
from app.db.repositories.rule_sets import RuleSetRepository
from app.db.session import SessionLocal
from app.domain.promotions import PromotionRule, RuleSetSnapshot


@dataclass(frozen=True, slots=True)
class RedemptionEligibilityResult:
    """Validated customer 30-day promotion eligibility status."""

    rule_set_id: uuid.UUID
    rule_set_code: str
    customer_id: str
    rule_id: str | None
    eligible: bool
    active_redeemed_rule_ids: tuple[str, ...]


def _find_30d_rule_in_snapshot(
    snapshot: RuleSetSnapshot,
    *,
    rule_set_code: str,
    version_number: int,
    rule_id: str,
) -> PromotionRule:
    matching_rule = next((r for r in snapshot.rules if r.rule_id == rule_id), None)
    if matching_rule is None:
        raise NotFoundError(
            f"Rule {rule_id!r} not found in rule_set {rule_set_code!r} version {version_number}"
        )
    if not matching_rule.customer_eligibility.once_per_30_days:
        raise RuleValidationError(
            f"Rule {rule_id!r} is not configured as once_per_30_days"
        )
    return matching_rule


class RedemptionService:
    """Coordinates reservation, confirmation, release, and active eligibility lookups."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] = SessionLocal,
        *,
        redemption_repo: RedemptionRepository | None = None,
        rule_set_repo: RuleSetRepository | None = None,
        quote_repo: QuoteRepository | None = None,
        default_ttl_seconds: int | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._redemption_repo = redemption_repo or RedemptionRepository()
        self._rule_set_repo = rule_set_repo or RuleSetRepository()
        self._quote_repo = quote_repo or QuoteRepository(
            rule_set_repo=self._rule_set_repo
        )
        self._default_ttl_seconds = (
            settings.default_redemption_ttl_seconds
            if default_ttl_seconds is None
            else default_ttl_seconds
        )

    def reserve(
        self,
        *,
        rule_set_code: str = "default",
        customer_id: str,
        rule_id: str,
        branch_id: str | None = None,
        quote_id: uuid.UUID | None = None,
        ttl_seconds: int | None = None,
        window_days: int = 30,
        redemption_id: uuid.UUID | None = None,
    ) -> PromotionRedemptionModel:
        """Create a short-TTL reservation hold scoped to a ruleset, customer, and rule.

        Does not accept order_id or client-supplied timestamps; database triggers set
        all authoritative timestamps and enforce the 30-day GiST exclusion constraint.
        """
        effective_ttl = (
            self._default_ttl_seconds if ttl_seconds is None else ttl_seconds
        )
        if not isinstance(rule_set_code, str) or not rule_set_code.strip():
            raise RuleValidationError("rule_set_code must be a non-empty string")
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise CartValidationError("customer_id must be a non-empty string")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise RuleValidationError("rule_id must be a non-empty string")
        if branch_id is not None and (
            not isinstance(branch_id, str) or not branch_id.strip()
        ):
            raise CartValidationError(
                "branch_id must be a non-empty string when provided"
            )
        if (
            isinstance(effective_ttl, bool)
            or isinstance(window_days, bool)
            or effective_ttl < 1
            or window_days < 1
        ):
            raise RuleValidationError("ttl_seconds and window_days must be >= 1")

        cleaned_code = rule_set_code.strip()
        cleaned_customer = customer_id.strip()
        cleaned_rule_id = rule_id.strip()
        cleaned_branch = branch_id.strip() if branch_id is not None else None

        session = self._session_factory()
        try:
            if quote_id is not None:
                quote_row = self._quote_repo.get_quote(session, quote_id)
                raw_ctx = quote_row.customer_context_json
                quote_customer = (
                    raw_ctx.get("customer_id") if isinstance(raw_ctx, dict) else None
                )
                if not isinstance(quote_customer, str) or not quote_customer.strip():
                    raise CartValidationError(
                        f"Quote {quote_id} is missing valid customer context"
                    )
                if quote_customer.strip() != cleaned_customer:
                    raise CartValidationError(
                        f"Quote {quote_id} belongs to customer {quote_customer.strip()!r}, "
                        f"not {cleaned_customer!r}"
                    )

                rs_row = self._rule_set_repo.get_by_id(session, quote_row.rule_set_id)
                if rs_row.code != cleaned_code:
                    raise RuleValidationError(
                        f"Quote {quote_id} belongs to rule_set {rs_row.code!r}, not {cleaned_code!r}"
                    )
                version_row, snapshot = self._rule_set_repo.get_version(
                    session,
                    version_id=quote_row.rule_set_version_id,
                    verify_hash=True,
                )
            else:
                rs_row, version_row, _activation, snapshot = (
                    self._rule_set_repo.get_active_version_by_code(
                        session, code=cleaned_code, verify_hash=True
                    )
                )

            _find_30d_rule_in_snapshot(
                snapshot,
                rule_set_code=cleaned_code,
                version_number=version_row.version_number,
                rule_id=cleaned_rule_id,
            )

            row = self._redemption_repo.reserve(
                session,
                rule_set_id=rs_row.id,
                rule_set_version_id=version_row.id,
                customer_id=cleaned_customer,
                rule_id=cleaned_rule_id,
                branch_id=cleaned_branch,
                quote_id=quote_id,
                ttl_seconds=effective_ttl,
                window_days=window_days,
                redemption_id=redemption_id,
            )
            session.commit()
            return row
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def confirm(
        self,
        *,
        redemption_id: uuid.UUID,
        order_id: str | None = None,
    ) -> PromotionRedemptionModel:
        """Confirm a RESERVED hold strictly before DB expiry, recovering cleanly on rollback."""
        if order_id is not None and (not isinstance(order_id, str) or not order_id.strip()):
            raise CartValidationError("order_id cannot be blank when provided")
        session = self._session_factory()
        try:
            row = self._redemption_repo.confirm(
                session,
                redemption_id=redemption_id,
                order_id=order_id,
                session_factory=self._session_factory,
            )
            session.commit()
            return row
        except Exception:
            if session.in_transaction():
                session.rollback()
            raise
        finally:
            session.close()

    def release(self, *, redemption_id: uuid.UUID) -> PromotionRedemptionModel:
        """Release an active RESERVED hold cleanly without touching DB-controlled timestamps directly."""
        session = self._session_factory()
        try:
            row = self._redemption_repo.release(session, redemption_id=redemption_id)
            session.commit()
            return row
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def get_redemption(self, redemption_id: uuid.UUID) -> PromotionRedemptionModel:
        """Fetch a persisted redemption record by ID."""
        session = self._session_factory()
        try:
            return self._redemption_repo.get_redemption(session, redemption_id)
        finally:
            session.close()

    def get_active_redeemed_rule_ids(
        self,
        *,
        rule_set_id: uuid.UUID,
        customer_id: str,
        include_reserved: bool = True,
    ) -> frozenset[str]:
        """Return currently active reserved/confirmed rule IDs for a customer in one ruleset."""
        session = self._session_factory()
        try:
            return self._redemption_repo.list_active_redeemed_rule_ids(
                session,
                rule_set_id=rule_set_id,
                customer_id=customer_id,
                include_reserved=include_reserved,
            )
        finally:
            session.close()

    def check_eligibility(
        self,
        *,
        rule_set_code: str = "default",
        customer_id: str,
        rule_id: str | None = None,
        include_reserved: bool = True,
    ) -> RedemptionEligibilityResult:
        """Check 30-day eligibility, validating active ruleset & rule configuration when rule_id is supplied."""
        if not isinstance(rule_set_code, str) or not rule_set_code.strip():
            raise RuleValidationError("rule_set_code must be a non-empty string")
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise CartValidationError("customer_id must be a non-empty string")
        cleaned_code = rule_set_code.strip()
        cleaned_customer = customer_id.strip()

        cleaned_rule: str | None = None
        if rule_id is not None:
            if not isinstance(rule_id, str) or not rule_id.strip():
                raise RuleValidationError(
                    "rule_id must be a non-empty string when provided"
                )
            cleaned_rule = rule_id.strip()

        session = self._session_factory()
        try:
            if cleaned_rule is not None:
                rs_row, version_row, _activation, snapshot = (
                    self._rule_set_repo.get_active_version_by_code(
                        session, code=cleaned_code, verify_hash=True
                    )
                )
                _find_30d_rule_in_snapshot(
                    snapshot,
                    rule_set_code=cleaned_code,
                    version_number=version_row.version_number,
                    rule_id=cleaned_rule,
                )
            else:
                rs_row = self._rule_set_repo.get_by_code(session, cleaned_code)

            active_ids = self._redemption_repo.list_active_redeemed_rule_ids(
                session,
                rule_set_id=rs_row.id,
                customer_id=cleaned_customer,
                include_reserved=include_reserved,
            )
            eligible = True if cleaned_rule is None else (cleaned_rule not in active_ids)
            return RedemptionEligibilityResult(
                rule_set_id=rs_row.id,
                rule_set_code=rs_row.code,
                customer_id=cleaned_customer,
                rule_id=cleaned_rule,
                eligible=eligible,
                active_redeemed_rule_ids=tuple(sorted(active_ids)),
            )
        finally:
            session.close()
