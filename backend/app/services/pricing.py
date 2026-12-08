"""Pricing orchestration service enforcing DB isolation, pinned snapshots, and quote persistence."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.exceptions import (
    CartValidationError,
    CurrencyMismatchError,
    RuleValidationError,
)
from app.db.models import PricingQuoteModel
from app.db.repositories.quotes import PersistedOptimizerConfig, QuoteRepository
from app.db.repositories.redemptions import RedemptionRepository
from app.db.session import SessionLocal
from app.domain.cart import Cart, CustomerContext
from app.domain.pricing import PricingQuoteResult
from app.engine.eligibility import normalize_utc
from app.engine.optimizer import OptimizationResult, SearchBudget, optimize_pricing
from app.services.snapshot_cache import CompiledRuleSetSnapshot, RuleSetSnapshotCache


@dataclass(frozen=True, slots=True)
class PriceCartResult:
    """Complete result from cart pricing and immutable quote persistence."""

    quote_row: PricingQuoteModel
    rule_set_code: str
    quote: PricingQuoteResult
    optimization_result: OptimizationResult


class PricingService:
    """Coordinates snapshot pinning, pre-search DB eligibility reads, pure optimization, and quote storage."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] = SessionLocal,
        *,
        snapshot_cache: RuleSetSnapshotCache | None = None,
        quote_repo: QuoteRepository | None = None,
        redemption_repo: RedemptionRepository | None = None,
        default_max_nodes: int | None = None,
        default_max_time_ms: float | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._snapshot_cache = snapshot_cache or RuleSetSnapshotCache(session_factory)
        self._quote_repo = quote_repo or QuoteRepository()
        self._redemption_repo = redemption_repo or RedemptionRepository()
        self._default_max_nodes = (
            settings.optimizer_search_budget
            if default_max_nodes is None
            else default_max_nodes
        )
        self._default_max_time_ms = (
            settings.optimizer_max_time_ms
            if default_max_time_ms is None
            else default_max_time_ms
        )

    def _read_30d_redeemed_rules(
        self,
        snapshot: CompiledRuleSetSnapshot,
        *,
        customer_id: str,
    ) -> frozenset[str]:
        if not snapshot.has_once_per_30_days:
            return frozenset()

        read_session = self._session_factory()
        try:
            return self._redemption_repo.list_active_redeemed_rule_ids(
                read_session,
                rule_set_id=snapshot.rule_set_id,
                customer_id=customer_id,
                include_reserved=True,
            )
        finally:
            read_session.close()

    def _persist_quote(
        self,
        *,
        snapshot: CompiledRuleSetSnapshot,
        cart: Cart,
        customer_ctx: CustomerContext,
        evaluated_at: datetime,
        opt_result: OptimizationResult,
        persisted_config: PersistedOptimizerConfig,
        quote_id: uuid.UUID | None,
    ) -> PricingQuoteModel:
        write_session = self._session_factory()
        try:
            row = self._quote_repo.save_quote(
                write_session,
                rule_set_id=snapshot.rule_set_id,
                rule_set_version_id=snapshot.version_id,
                cart=cart,
                customer=customer_ctx,
                evaluated_at=evaluated_at,
                optimizer_result=opt_result,
                config=persisted_config,
                quote_id=quote_id,
            )
            write_session.commit()
            return row
        except Exception:
            write_session.rollback()
            raise
        finally:
            write_session.close()

    def price_cart(
        self,
        *,
        cart: Cart,
        customer_id: str,
        branch_id: str | None = None,
        monthly_visit_count: int = 1,
        rule_set_code: str = "default",
        evaluated_at: datetime | None = None,
        max_nodes: int | None = None,
        max_time_ms: float | None = None,
        max_candidates_per_rule: int = 1024,
        max_total_candidates: int = 4096,
        enable_decomposition: bool = True,
        quote_id: uuid.UUID | None = None,
    ) -> PriceCartResult:
        """Price `cart` against one pinned snapshot with zero DB connections held during optimization."""
        if not isinstance(rule_set_code, str) or not rule_set_code.strip():
            raise RuleValidationError("rule_set_code must be a non-empty string")
        if not isinstance(customer_id, str) or not customer_id.strip():
            raise CartValidationError("customer_id must be a non-empty string")
        if branch_id is not None and (
            not isinstance(branch_id, str) or not branch_id.strip()
        ):
            raise CartValidationError(
                "branch_id must be a non-empty string when provided"
            )
        if isinstance(monthly_visit_count, bool) or monthly_visit_count < 1:
            raise CartValidationError("monthly_visit_count must be >= 1")

        effective_max_nodes = (
            self._default_max_nodes if max_nodes is None else max_nodes
        )
        effective_max_time_ms = (
            self._default_max_time_ms if max_time_ms is None else max_time_ms
        )
        if (
            effective_max_time_ms is not None
            and (
                isinstance(effective_max_time_ms, bool)
                or not isinstance(effective_max_time_ms, (int, float))
                or not math.isfinite(effective_max_time_ms)
                or effective_max_time_ms <= 0.0
            )
        ):
            raise RuleValidationError(
                "max_time_ms must be a finite positive number"
            )
        try:
            persisted_config = PersistedOptimizerConfig(
                max_nodes=effective_max_nodes,
                max_time_ms=effective_max_time_ms,
                max_candidates_per_rule=max_candidates_per_rule,
                max_total_candidates=max_total_candidates,
                enable_decomposition=enable_decomposition,
            )
        except ValidationError as exc:
            raise RuleValidationError(f"Invalid optimizer configuration: {exc}") from exc

        # 1. Pin one immutable snapshot for the entire evaluation.
        snapshot = self._snapshot_cache.get_by_code(rule_set_code.strip())

        # 2. Validate cart currency against pinned snapshot currency.
        if cart.currency != snapshot.currency:
            raise CurrencyMismatchError(
                f"Cart currency {cart.currency} does not match rule set "
                f"{snapshot.rule_set_code!r} currency {snapshot.currency}"
            )

        # 3. Capture one consistent evaluation timestamp across eligibility, engine, and quote persistence.
        eval_ts = (
            normalize_utc(evaluated_at)
            if evaluated_at is not None
            else datetime.now(timezone.utc)
        )

        # 4. Perform DB eligibility reads and release session/connection BEFORE optimization.
        cleaned_customer = customer_id.strip()
        cleaned_branch = branch_id.strip() if branch_id is not None else None
        redeemed_ids = self._read_30d_redeemed_rules(
            snapshot, customer_id=cleaned_customer
        )
        customer_ctx = CustomerContext(
            customer_id=cleaned_customer,
            branch_id=cleaned_branch,
            monthly_visit_count=monthly_visit_count,
            redeemed_rule_ids_30d=redeemed_ids,
        )

        # 5. Invoke pure pricing engine with zero open DB transactions.
        budget = SearchBudget(
            max_nodes=persisted_config.max_nodes,
            max_time_ms=persisted_config.max_time_ms,
        )

        opt_result = optimize_pricing(
            cart,
            snapshot.compiled_index,
            customer_ctx,
            eval_ts,
            budget=budget,
            max_candidates_per_rule=max_candidates_per_rule,
            max_total_candidates=max_total_candidates,
            enable_decomposition=enable_decomposition,
        )

        # 6. Persist resulting quote in a short-lived post-optimization transaction.
        quote_row = self._persist_quote(
            snapshot=snapshot,
            cart=cart,
            customer_ctx=customer_ctx,
            evaluated_at=eval_ts,
            opt_result=opt_result,
            persisted_config=persisted_config,
            quote_id=quote_id,
        )

        return PriceCartResult(
            quote_row=quote_row,
            rule_set_code=snapshot.rule_set_code,
            quote=opt_result.quote,
            optimization_result=opt_result,
        )
