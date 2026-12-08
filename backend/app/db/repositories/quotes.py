"""Pricing quote persistence and deterministic historical replay verification."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError, SnapshotIntegrityError
from app.db.models import PricingQuoteModel
from app.db.repositories.rule_sets import RuleSetRepository
from app.domain.cart import Cart, CustomerContext
from app.domain.pricing import OptimalityStatus, PricingQuoteResult
from app.engine.optimizer import OptimizationResult, SearchBudget, optimize_pricing
from app.engine.rule_index import CompiledRuleIndex
from app.engine.version import get_engine_identity

TerminationReason = Literal["NONE", "NODE_LIMIT", "TIME_LIMIT", "CANDIDATE_CAP"]
ReplayStatus = Literal[
    "REPLAY_EXACT_MATCH",
    "STORED_SNAPSHOT_VERIFIED_TIME_LIMITED",
    "STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH",
    "STORED_SNAPSHOT_VERIFIED_BUILD_MISMATCH",
    "REPLAY_DIVERGENCE_DETECTED",
]


class PersistedOptimizerConfig(BaseModel):
    """Exact optimizer execution parameters stored alongside every quote."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_nodes: StrictInt = Field(ge=1)
    max_time_ms: float | None = Field(default=None, gt=0.0)
    max_candidates_per_rule: StrictInt = Field(default=1024, ge=1)
    max_total_candidates: StrictInt = Field(default=4096, ge=1)
    enable_decomposition: StrictBool = True

    @field_validator("max_time_ms")
    @classmethod
    def _validate_finite_max_time_ms(cls, value: float | None) -> float | None:
        if value is not None and (isinstance(value, bool) or not math.isfinite(value)):
            raise ValueError("max_time_ms must be a finite positive number")
        return value


@dataclass(frozen=True, slots=True)
class ReplayVerificationResult:
    """Outcome of loading and verifying/replaying a persisted historical quote."""

    quote_id: uuid.UUID
    verification_status: ReplayStatus
    quote: PricingQuoteResult
    rule_set_id: uuid.UUID
    rule_set_version_id: uuid.UUID
    rule_set_version_number: int
    termination_reason: str
    stored_engine_version: str
    stored_engine_build_id: str
    recomputed_quote: PricingQuoteResult | None = None
    mismatch_details: str | None = None


def determine_termination_reason(
    opt_result: OptimizationResult,
    config: PersistedOptimizerConfig,
) -> TerminationReason:
    """Classify why optimization ended based on completeness, status, and budget."""
    cand_gen = opt_result.candidate_generation
    meta = opt_result.quote.optimization

    if not cand_gen.is_search_space_complete:
        hit_count_cap = (
            len(cand_gen.capped_rule_ids) > 0
            or cand_gen.total_candidates_generated >= config.max_total_candidates
        )
        if config.max_time_ms is None:
            return "CANDIDATE_CAP"
        if hit_count_cap and (meta is None or (meta.elapsed_ms or 0.0) < config.max_time_ms):
            return "CANDIDATE_CAP"
        return "TIME_LIMIT"

    if meta is None or meta.optimality_status in (
        OptimalityStatus.OPTIMAL,
        OptimalityStatus.NO_PROMOTIONS,
    ):
        return "NONE"

    if meta.optimality_status in (
        OptimalityStatus.BUDGET_EXHAUSTED,
        OptimalityStatus.BUDGET_EXHAUSTED_FALLBACK,
    ):
        if config.max_time_ms is not None and meta.nodes_explored < config.max_nodes:
            return "TIME_LIMIT"
        return "NODE_LIMIT"

    return "NONE"


def _serialize_customer_context(customer: CustomerContext) -> dict[str, Any]:
    return {
        "customer_id": customer.customer_id,
        "branch_id": customer.branch_id,
        "monthly_visit_count": customer.monthly_visit_count,
        "redeemed_rule_ids_30d": sorted(customer.redeemed_rule_ids_30d),
    }


def _reconstruct_stored_quote(row: PricingQuoteModel) -> PricingQuoteResult:
    try:
        return PricingQuoteResult.model_validate(
            {
                "currency": row.currency,
                "rule_set_version": row.rule_set_version_number,
                "original_total_minor": row.original_total_minor,
                "total_discount_minor": row.total_discount_minor,
                "final_total_minor": row.final_total_minor,
                "lines": row.lines_json,
                "trace": row.pricing_trace_json,
                "optimization": row.optimization_json,
            }
        )
    except Exception as exc:
        raise SnapshotIntegrityError(
            f"Stored quote {row.id} failed financial/schema validation: {exc}"
        ) from exc


class QuoteRepository:
    """Append-only repository for persisted pricing quotes and verified historical replay."""

    def __init__(self, rule_set_repo: RuleSetRepository | None = None) -> None:
        self._rule_set_repo = rule_set_repo or RuleSetRepository()

    def save_quote(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        rule_set_version_id: uuid.UUID,
        cart: Cart,
        customer: CustomerContext,
        evaluated_at: datetime,
        optimizer_result: OptimizationResult,
        config: PersistedOptimizerConfig,
        quote_id: uuid.UUID | None = None,
    ) -> PricingQuoteModel:
        quote = optimizer_result.quote
        ident = get_engine_identity()
        termination_reason = determine_termination_reason(optimizer_result, config)
        opt_status = (
            quote.optimization.optimality_status.value
            if quote.optimization is not None
            else OptimalityStatus.OPTIMAL.value
        )

        row = PricingQuoteModel(
            id=quote_id or uuid.uuid4(),
            rule_set_id=rule_set_id,
            rule_set_version_id=rule_set_version_id,
            rule_set_version_number=quote.rule_set_version,
            currency=quote.currency,
            cart_input_json=cart.model_dump(mode="json"),
            customer_context_json=_serialize_customer_context(customer),
            evaluated_at=evaluated_at,
            engine_version=ident.engine_version,
            engine_build_id=ident.engine_build_id,
            optimizer_config_json=config.model_dump(mode="json"),
            is_search_space_complete=optimizer_result.candidate_generation.is_search_space_complete,
            termination_reason=termination_reason,
            original_total_minor=quote.original_total_minor,
            total_discount_minor=quote.total_discount_minor,
            final_total_minor=quote.final_total_minor,
            optimality_status=opt_status,
            best_lower_bound_minor=(
                quote.optimization.best_lower_bound_minor if quote.optimization else None
            ),
            optimality_gap_minor=(
                quote.optimization.optimality_gap_minor if quote.optimization else None
            ),
            lines_json=[line.model_dump(mode="json") for line in quote.lines],
            pricing_trace_json=quote.trace.model_dump(mode="json"),
            optimization_json=(
                quote.optimization.model_dump(mode="json")
                if quote.optimization is not None
                else None
            ),
        )
        session.add(row)
        session.flush()
        return row

    def get_quote(self, session: Session, quote_id: uuid.UUID) -> PricingQuoteModel:
        row = session.get(PricingQuoteModel, quote_id)
        if row is None:
            raise NotFoundError(f"PricingQuote {quote_id} not found")
        return row

    def verify_and_replay_quote(
        self,
        session: Session,
        quote_id: uuid.UUID,
        *,
        current_engine_version: str | None = None,
        current_build_id: str | None = None,
    ) -> ReplayVerificationResult:
        """Verify stored snapshot integrity and deterministically replay when eligible."""
        row = self.get_quote(session, quote_id)

        # 1. Verify immutable rule-set snapshot SHA-256 and reconstruct snapshot
        version_row, snapshot = self._rule_set_repo.get_version(
            session, version_id=row.rule_set_version_id, verify_hash=True
        )
        if (
            version_row.rule_set_id != row.rule_set_id
            or version_row.version_number != row.rule_set_version_number
        ):
            raise SnapshotIntegrityError(
                f"PricingQuote {row.id} rule-set/version lineage mismatch"
            )

        # 2. Verify stored quote totals, lines, and trace conservation
        stored_quote = _reconstruct_stored_quote(row)

        # 3. Validate persisted optimizer config
        try:
            config = PersistedOptimizerConfig.model_validate(row.optimizer_config_json)
        except Exception as exc:
            raise SnapshotIntegrityError(
                f"PricingQuote {row.id} invalid optimizer_config_json: {exc}"
            ) from exc

        runtime_ident = get_engine_identity()
        expected_version = (
            current_engine_version
            if current_engine_version is not None
            else runtime_ident.engine_version
        )
        expected_build = (
            current_build_id
            if current_build_id is not None
            else runtime_ident.engine_build_id
        )

        # 4. Require BOTH engine_version AND engine_build_id before exact recomputation
        if row.engine_version != expected_version:
            return ReplayVerificationResult(
                quote_id=row.id,
                verification_status="STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH",
                quote=stored_quote,
                rule_set_id=row.rule_set_id,
                rule_set_version_id=row.rule_set_version_id,
                rule_set_version_number=row.rule_set_version_number,
                termination_reason=row.termination_reason,
                stored_engine_version=row.engine_version,
                stored_engine_build_id=row.engine_build_id,
            )

        if row.engine_build_id != expected_build:
            return ReplayVerificationResult(
                quote_id=row.id,
                verification_status="STORED_SNAPSHOT_VERIFIED_BUILD_MISMATCH",
                quote=stored_quote,
                rule_set_id=row.rule_set_id,
                rule_set_version_id=row.rule_set_version_id,
                rule_set_version_number=row.rule_set_version_number,
                termination_reason=row.termination_reason,
                stored_engine_version=row.engine_version,
                stored_engine_build_id=row.engine_build_id,
            )

        # 5. Never promise exact recomputation if original search hit a wall-clock TIME_LIMIT
        if row.termination_reason == "TIME_LIMIT":
            return ReplayVerificationResult(
                quote_id=row.id,
                verification_status="STORED_SNAPSHOT_VERIFIED_TIME_LIMITED",
                quote=stored_quote,
                rule_set_id=row.rule_set_id,
                rule_set_version_id=row.rule_set_version_id,
                rule_set_version_number=row.rule_set_version_number,
                termination_reason=row.termination_reason,
                stored_engine_version=row.engine_version,
                stored_engine_build_id=row.engine_build_id,
            )

        # 6. Deterministically recompute against immutable snapshot and historical context
        cart = Cart.model_validate(row.cart_input_json)
        customer = CustomerContext.model_validate(row.customer_context_json)
        index = CompiledRuleIndex.from_snapshot(snapshot)
        recomputed = optimize_pricing(
            cart,
            index,
            customer,
            row.evaluated_at,
            budget=SearchBudget(max_nodes=config.max_nodes, max_time_ms=None),
            max_candidates_per_rule=config.max_candidates_per_rule,
            max_total_candidates=config.max_total_candidates,
            enable_decomposition=config.enable_decomposition,
        )
        rq = recomputed.quote

        divergences: list[str] = []
        if recomputed.candidate_generation.is_search_space_complete != row.is_search_space_complete:
            divergences.append("is_search_space_complete")
        if rq.final_total_minor != stored_quote.final_total_minor:
            divergences.append("final_total_minor")
        if rq.total_discount_minor != stored_quote.total_discount_minor:
            divergences.append("total_discount_minor")
        if rq.lines != stored_quote.lines:
            divergences.append("lines")
        if rq.trace != stored_quote.trace:
            divergences.append("trace")
        if (rq.optimization is None) != (stored_quote.optimization is None):
            divergences.append("optimization_presence")
        elif rq.optimization is not None and stored_quote.optimization is not None:
            if rq.optimization.optimality_status != stored_quote.optimization.optimality_status:
                divergences.append("optimality_status")
            if rq.optimization.best_lower_bound_minor != stored_quote.optimization.best_lower_bound_minor:
                divergences.append("best_lower_bound_minor")
            if rq.optimization.optimality_gap_minor != stored_quote.optimization.optimality_gap_minor:
                divergences.append("optimality_gap_minor")

        if divergences:
            return ReplayVerificationResult(
                quote_id=row.id,
                verification_status="REPLAY_DIVERGENCE_DETECTED",
                quote=stored_quote,
                rule_set_id=row.rule_set_id,
                rule_set_version_id=row.rule_set_version_id,
                rule_set_version_number=row.rule_set_version_number,
                termination_reason=row.termination_reason,
                stored_engine_version=row.engine_version,
                stored_engine_build_id=row.engine_build_id,
                recomputed_quote=rq,
                mismatch_details=", ".join(divergences),
            )

        return ReplayVerificationResult(
            quote_id=row.id,
            verification_status="REPLAY_EXACT_MATCH",
            quote=rq,
            rule_set_id=row.rule_set_id,
            rule_set_version_id=row.rule_set_version_id,
            rule_set_version_number=row.rule_set_version_number,
            termination_reason=row.termination_reason,
            stored_engine_version=row.engine_version,
            stored_engine_build_id=row.engine_build_id,
            recomputed_quote=rq,
        )
