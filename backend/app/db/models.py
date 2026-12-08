"""SQLAlchemy 2.0 ORM models for PromoForge PostgreSQL 16 persistence."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint, JSONB, TSTZRANGE, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class RuleSetModel(Base):
    """Logical rule-set workspace holding mutable draft rules and version counter."""

    __tablename__ = "rule_sets"
    __table_args__ = (
        CheckConstraint("btrim(code) <> ''", name="chk_rs_code_nonempty"),
        CheckConstraint("btrim(name) <> ''", name="chk_rs_name_nonempty"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="chk_rs_currency_iso3"),
        CheckConstraint(
            "jsonb_typeof(draft_rules_json) = 'array'",
            name="chk_rs_draft_is_array",
        ),
        CheckConstraint("draft_revision >= 1", name="chk_rs_draft_rev_pos"),
        CheckConstraint("next_version_number >= 1", name="chk_rs_next_ver_pos"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    draft_rules_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"), default=list
    )
    draft_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1"), default=1
    )
    next_version_number: Mapped[int] = mapped_column(
        BigInteger, nullable=False, server_default=text("1"), default=1
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RuleSetVersionModel(Base):
    """Append-only immutable snapshot of validated rules scoped to a rule set."""

    __tablename__ = "rule_set_versions"
    __table_args__ = (
        UniqueConstraint(
            "rule_set_id", "version_number", name="uq_rsv_ruleset_version"
        ),
        UniqueConstraint("id", "rule_set_id", name="uq_rsv_id_ruleset"),
        UniqueConstraint(
            "id", "rule_set_id", "version_number", name="uq_rsv_id_ruleset_ver"
        ),
        CheckConstraint("version_number >= 1", name="chk_rsv_ver_pos"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="chk_rsv_currency_iso3"),
        CheckConstraint(
            "jsonb_typeof(rules_json) = 'array'", name="chk_rsv_rules_is_array"
        ),
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name="chk_rsv_sha256_hex"
        ),
        CheckConstraint("btrim(created_by) <> ''", name="chk_rsv_created_by"),
        Index("idx_rsv_ruleset_created", "rule_set_id", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rule_sets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rules_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'system'"), default="system"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RuleSetActivationModel(Base):
    """Atomic active published-version pointer per rule set."""

    __tablename__ = "rule_set_activations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["active_version_id", "rule_set_id", "active_version_number"],
            [
                "rule_set_versions.id",
                "rule_set_versions.rule_set_id",
                "rule_set_versions.version_number",
            ],
            name="fk_activation_version",
            ondelete="RESTRICT",
        ),
        CheckConstraint("btrim(published_by) <> ''", name="chk_rsa_published_by"),
    )

    rule_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rule_sets.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    active_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    active_version_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    published_by: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'system'"), default="system"
    )


class PricingQuoteModel(Base):
    """Immutable persisted pricing quote recording exact inputs, config, and trace."""

    __tablename__ = "pricing_quotes"
    __table_args__ = (
        UniqueConstraint(
            "id",
            "rule_set_id",
            "rule_set_version_id",
            name="uq_pq_id_ruleset_version",
        ),
        ForeignKeyConstraint(
            ["rule_set_version_id", "rule_set_id", "rule_set_version_number"],
            [
                "rule_set_versions.id",
                "rule_set_versions.rule_set_id",
                "rule_set_versions.version_number",
            ],
            name="fk_quote_version",
            ondelete="RESTRICT",
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="chk_pq_currency_iso3"),
        CheckConstraint(
            "jsonb_typeof(cart_input_json) = 'object'", name="chk_pq_cart_obj"
        ),
        CheckConstraint(
            "jsonb_typeof(customer_context_json) = 'object'", name="chk_pq_cust_obj"
        ),
        CheckConstraint(
            "jsonb_typeof(optimizer_config_json) = 'object'",
            name="chk_pq_opt_cfg_obj",
        ),
        CheckConstraint(
            "jsonb_typeof(lines_json) = 'array'", name="chk_pq_lines_arr"
        ),
        CheckConstraint(
            "jsonb_typeof(pricing_trace_json) = 'object'", name="chk_pq_trace_obj"
        ),
        CheckConstraint("btrim(engine_version) <> ''", name="chk_pq_engine_ver_nonempty"),
        CheckConstraint(
            "btrim(engine_build_id) <> ''", name="chk_pq_engine_build_nonempty"
        ),
        CheckConstraint("original_total_minor >= 0", name="chk_pq_orig_nonneg"),
        CheckConstraint(
            "total_discount_minor >= 0 AND total_discount_minor <= original_total_minor",
            name="chk_pq_disc_bounds",
        ),
        CheckConstraint(
            "final_total_minor = original_total_minor - total_discount_minor",
            name="chk_pq_final_conserved",
        ),
        CheckConstraint(
            "optimality_status IN ('OPTIMAL', 'FEASIBLE_NOT_PROVEN', "
            "'BUDGET_EXHAUSTED', 'BUDGET_EXHAUSTED_FALLBACK', "
            "'INCOMPLETE_CANDIDATES', 'NO_PROMOTIONS')",
            name="chk_pq_status_enum",
        ),
        CheckConstraint(
            "termination_reason IN ('NONE', 'NODE_LIMIT', 'TIME_LIMIT', 'CANDIDATE_CAP')",
            name="chk_pq_termination_reason",
        ),
        CheckConstraint(
            "(is_search_space_complete = TRUE AND termination_reason <> 'CANDIDATE_CAP' "
            "AND optimality_status <> 'INCOMPLETE_CANDIDATES') "
            "OR (is_search_space_complete = FALSE AND termination_reason IN ('CANDIDATE_CAP', 'TIME_LIMIT') "
            "AND optimality_status = 'INCOMPLETE_CANDIDATES')",
            name="chk_pq_complete_status_align",
        ),
        CheckConstraint(
            "optimality_status NOT IN ('OPTIMAL', 'NO_PROMOTIONS') OR termination_reason = 'NONE'",
            name="chk_pq_optimal_none_termination",
        ),
        CheckConstraint(
            "best_lower_bound_minor IS NULL OR "
            "(best_lower_bound_minor >= 0 AND best_lower_bound_minor <= final_total_minor)",
            name="chk_pq_lb_valid",
        ),
        CheckConstraint(
            "optimality_gap_minor IS NULL OR optimality_gap_minor >= 0",
            name="chk_pq_gap_nonneg",
        ),
        CheckConstraint(
            "optimality_status <> 'INCOMPLETE_CANDIDATES' "
            "OR (best_lower_bound_minor IS NULL AND optimality_gap_minor IS NULL)",
            name="chk_pq_incomplete_null_lb",
        ),
        Index(
            "idx_quotes_version_created",
            "rule_set_version_id",
            text("created_at DESC"),
        ),
        Index("idx_quotes_created", text("created_at DESC")),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rule_sets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    rule_set_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    rule_set_version_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    cart_input_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    customer_context_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False
    )
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    engine_version: Mapped[str] = mapped_column(Text, nullable=False)
    engine_build_id: Mapped[str] = mapped_column(Text, nullable=False)
    optimizer_config_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False
    )
    is_search_space_complete: Mapped[bool] = mapped_column(Boolean, nullable=False)
    termination_reason: Mapped[str] = mapped_column(Text, nullable=False)
    original_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_discount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    final_total_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    optimality_status: Mapped[str] = mapped_column(Text, nullable=False)
    best_lower_bound_minor: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    optimality_gap_minor: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    lines_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    pricing_trace_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    optimization_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PromotionRedemptionModel(Base):
    """Concurrency-safe 30-day promotion reservation and confirmation record."""

    __tablename__ = "promotion_redemptions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["rule_set_version_id", "rule_set_id"],
            ["rule_set_versions.id", "rule_set_versions.rule_set_id"],
            name="fk_pr_version",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["quote_id", "rule_set_id", "rule_set_version_id"],
            [
                "pricing_quotes.id",
                "pricing_quotes.rule_set_id",
                "pricing_quotes.rule_set_version_id",
            ],
            name="fk_pr_quote",
            ondelete="RESTRICT",
        ),
        CheckConstraint("btrim(customer_id) <> ''", name="chk_pr_customer_nonempty"),
        CheckConstraint("btrim(rule_id) <> ''", name="chk_pr_rule_nonempty"),
        CheckConstraint(
            "branch_id IS NULL OR btrim(branch_id) <> ''",
            name="chk_pr_branch_nonempty",
        ),
        CheckConstraint(
            "order_id IS NULL OR btrim(order_id) <> ''", name="chk_pr_order_nonempty"
        ),
        CheckConstraint(
            "status IN ('RESERVED', 'CONFIRMED', 'RELEASED', 'EXPIRED')",
            name="chk_pr_status_enum",
        ),
        CheckConstraint("ttl_seconds >= 1", name="chk_pr_ttl_pos"),
        CheckConstraint("window_days >= 1", name="chk_pr_window_pos"),
        CheckConstraint("expires_at > reserved_at", name="chk_pr_expires_after_res"),
        CheckConstraint("active_until > effective_from", name="chk_pr_active_range_pos"),
        CheckConstraint(
            "(status = 'RESERVED' AND order_id IS NULL AND confirmed_at IS NULL "
            "AND released_at IS NULL AND effective_from = reserved_at AND active_until = expires_at) "
            "OR (status = 'CONFIRMED' AND confirmed_at IS NOT NULL AND released_at IS NULL "
            "AND confirmed_at >= reserved_at AND confirmed_at < expires_at "
            "AND effective_from = confirmed_at "
            "AND active_until = confirmed_at + make_interval(days => window_days)) "
            "OR (status IN ('RELEASED', 'EXPIRED') AND order_id IS NULL "
            "AND confirmed_at IS NULL AND released_at IS NOT NULL "
            "AND released_at >= reserved_at AND effective_from = reserved_at "
            "AND active_until = expires_at)",
            name="chk_pr_state_timestamps",
        ),
        ExcludeConstraint(
            ("rule_set_id", "="),
            ("customer_id", "="),
            ("rule_id", "="),
            ("active_range", "&&"),
            name="excl_redemption_30d_window",
            using="gist",
            where=text("status IN ('RESERVED', 'CONFIRMED')"),
        ),
        Index(
            "idx_pr_cust_active",
            "rule_set_id",
            "customer_id",
            "status",
            "active_until",
        ),
        Index(
            "idx_pr_expiry",
            "expires_at",
            postgresql_where=text("status = 'RESERVED'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    rule_set_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("rule_sets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    rule_set_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    quote_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    customer_id: Mapped[str] = mapped_column(Text, nullable=False)
    rule_id: Mapped[str] = mapped_column(Text, nullable=False)
    branch_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    order_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'RESERVED'"), default="RESERVED"
    )
    ttl_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("900"), default=900
    )
    window_days: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("30"), default=30
    )
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    effective_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    active_until: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")
    )
    active_range: Mapped[Any] = mapped_column(
        TSTZRANGE,
        Computed("tstzrange(effective_from, active_until, '[)')", persisted=True),
        nullable=False,
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    released_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
