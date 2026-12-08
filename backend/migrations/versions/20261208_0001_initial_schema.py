"""Initial PostgreSQL 16 schema, composite FKs, GiST exclusions, and lifecycle triggers.

Revision ID: 20261208_0001
Revises: None
Create Date: 2026-12-08
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "20261208_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    # 1. rule_sets
    op.create_table(
        "rule_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "draft_rules_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "draft_revision",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "next_version_number",
            sa.BigInteger(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
        sa.CheckConstraint("btrim(code) <> ''", name="chk_rs_code_nonempty"),
        sa.CheckConstraint("btrim(name) <> ''", name="chk_rs_name_nonempty"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="chk_rs_currency_iso3"),
        sa.CheckConstraint(
            "jsonb_typeof(draft_rules_json) = 'array'",
            name="chk_rs_draft_is_array",
        ),
        sa.CheckConstraint("draft_revision >= 1", name="chk_rs_draft_rev_pos"),
        sa.CheckConstraint("next_version_number >= 1", name="chk_rs_next_ver_pos"),
    )

    # 2. rule_set_versions (append-only immutable snapshots)
    op.create_table(
        "rule_set_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "rules_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column(
            "created_by",
            sa.Text(),
            server_default=sa.text("'system'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["rule_set_id"], ["rule_sets.id"], ondelete="RESTRICT"
        ),
        sa.UniqueConstraint(
            "rule_set_id", "version_number", name="uq_rsv_ruleset_version"
        ),
        sa.UniqueConstraint("id", "rule_set_id", name="uq_rsv_id_ruleset"),
        sa.UniqueConstraint(
            "id", "rule_set_id", "version_number", name="uq_rsv_id_ruleset_ver"
        ),
        sa.CheckConstraint("version_number >= 1", name="chk_rsv_ver_pos"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="chk_rsv_currency_iso3"),
        sa.CheckConstraint(
            "jsonb_typeof(rules_json) = 'array'", name="chk_rsv_rules_is_array"
        ),
        sa.CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name="chk_rsv_sha256_hex"
        ),
        sa.CheckConstraint("btrim(created_by) <> ''", name="chk_rsv_created_by"),
    )
    op.create_index(
        "idx_rsv_ruleset_created",
        "rule_set_versions",
        ["rule_set_id", sa.text("created_at DESC")],
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_rule_set_version_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'rule_set_versions rows are immutable once created (id=%)', OLD.id
                USING ERRCODE = '22000';
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_rule_set_versions_immutable
            BEFORE UPDATE OR DELETE ON rule_set_versions
            FOR EACH ROW EXECUTE FUNCTION prevent_rule_set_version_mutation();
        """
    )

    # 3. rule_set_activations (atomic active pointer per rule_set)
    op.create_table(
        "rule_set_activations",
        sa.Column("rule_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("active_version_number", sa.BigInteger(), nullable=False),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "published_by",
            sa.Text(),
            server_default=sa.text("'system'"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("rule_set_id"),
        sa.ForeignKeyConstraint(
            ["rule_set_id"], ["rule_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["active_version_id", "rule_set_id", "active_version_number"],
            [
                "rule_set_versions.id",
                "rule_set_versions.rule_set_id",
                "rule_set_versions.version_number",
            ],
            name="fk_activation_version",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("btrim(published_by) <> ''", name="chk_rsa_published_by"),
    )

    # 4. pricing_quotes (append-only persisted quotes & replay snapshots)
    op.create_table(
        "pricing_quotes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_set_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_set_version_number", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column(
            "cart_input_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "customer_context_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("engine_version", sa.Text(), nullable=False),
        sa.Column("engine_build_id", sa.Text(), nullable=False),
        sa.Column(
            "optimizer_config_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("is_search_space_complete", sa.Boolean(), nullable=False),
        sa.Column("termination_reason", sa.Text(), nullable=False),
        sa.Column("original_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("total_discount_minor", sa.BigInteger(), nullable=False),
        sa.Column("final_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("optimality_status", sa.Text(), nullable=False),
        sa.Column("best_lower_bound_minor", sa.BigInteger(), nullable=True),
        sa.Column("optimality_gap_minor", sa.BigInteger(), nullable=True),
        sa.Column(
            "lines_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "pricing_trace_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "optimization_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["rule_set_id"], ["rule_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["rule_set_version_id", "rule_set_id", "rule_set_version_number"],
            [
                "rule_set_versions.id",
                "rule_set_versions.rule_set_id",
                "rule_set_versions.version_number",
            ],
            name="fk_quote_version",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "id",
            "rule_set_id",
            "rule_set_version_id",
            name="uq_pq_id_ruleset_version",
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="chk_pq_currency_iso3"),
        sa.CheckConstraint(
            "jsonb_typeof(cart_input_json) = 'object'", name="chk_pq_cart_obj"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(customer_context_json) = 'object'",
            name="chk_pq_cust_obj",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(optimizer_config_json) = 'object'",
            name="chk_pq_opt_cfg_obj",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(lines_json) = 'array'", name="chk_pq_lines_arr"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(pricing_trace_json) = 'object'", name="chk_pq_trace_obj"
        ),
        sa.CheckConstraint(
            "btrim(engine_version) <> ''", name="chk_pq_engine_ver_nonempty"
        ),
        sa.CheckConstraint(
            "btrim(engine_build_id) <> ''", name="chk_pq_engine_build_nonempty"
        ),
        sa.CheckConstraint("original_total_minor >= 0", name="chk_pq_orig_nonneg"),
        sa.CheckConstraint(
            "total_discount_minor >= 0 AND total_discount_minor <= original_total_minor",
            name="chk_pq_disc_bounds",
        ),
        sa.CheckConstraint(
            "final_total_minor = original_total_minor - total_discount_minor",
            name="chk_pq_final_conserved",
        ),
        sa.CheckConstraint(
            "optimality_status IN ('OPTIMAL', 'FEASIBLE_NOT_PROVEN', "
            "'BUDGET_EXHAUSTED', 'BUDGET_EXHAUSTED_FALLBACK', "
            "'INCOMPLETE_CANDIDATES', 'NO_PROMOTIONS')",
            name="chk_pq_status_enum",
        ),
        sa.CheckConstraint(
            "termination_reason IN ('NONE', 'NODE_LIMIT', 'TIME_LIMIT', 'CANDIDATE_CAP')",
            name="chk_pq_termination_reason",
        ),
        sa.CheckConstraint(
            "(is_search_space_complete = TRUE AND termination_reason <> 'CANDIDATE_CAP' "
            "AND optimality_status <> 'INCOMPLETE_CANDIDATES') "
            "OR (is_search_space_complete = FALSE AND termination_reason IN ('CANDIDATE_CAP', 'TIME_LIMIT') "
            "AND optimality_status = 'INCOMPLETE_CANDIDATES')",
            name="chk_pq_complete_status_align",
        ),
        sa.CheckConstraint(
            "optimality_status NOT IN ('OPTIMAL', 'NO_PROMOTIONS') OR termination_reason = 'NONE'",
            name="chk_pq_optimal_none_termination",
        ),
        sa.CheckConstraint(
            "best_lower_bound_minor IS NULL OR "
            "(best_lower_bound_minor >= 0 AND best_lower_bound_minor <= final_total_minor)",
            name="chk_pq_lb_valid",
        ),
        sa.CheckConstraint(
            "optimality_gap_minor IS NULL OR optimality_gap_minor >= 0",
            name="chk_pq_gap_nonneg",
        ),
        sa.CheckConstraint(
            "optimality_status <> 'INCOMPLETE_CANDIDATES' "
            "OR (best_lower_bound_minor IS NULL AND optimality_gap_minor IS NULL)",
            name="chk_pq_incomplete_null_lb",
        ),
    )
    op.create_index(
        "idx_quotes_version_created",
        "pricing_quotes",
        ["rule_set_version_id", sa.text("created_at DESC")],
    )
    op.create_index(
        "idx_quotes_created", "pricing_quotes", [sa.text("created_at DESC")]
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION prevent_quote_mutation()
        RETURNS TRIGGER AS $$
        BEGIN
            RAISE EXCEPTION 'pricing_quotes rows are immutable historical records (id=%)', OLD.id
                USING ERRCODE = '22000';
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_pricing_quotes_immutable
            BEFORE UPDATE OR DELETE ON pricing_quotes
            FOR EACH ROW EXECUTE FUNCTION prevent_quote_mutation();
        """
    )

    # 5. promotion_redemptions (GiST exclusion + DB-clock triggers)
    op.create_table(
        "promotion_redemptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_set_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rule_set_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("quote_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("customer_id", sa.Text(), nullable=False),
        sa.Column("rule_id", sa.Text(), nullable=False),
        sa.Column("branch_id", sa.Text(), nullable=True),
        sa.Column("order_id", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.Text(),
            server_default=sa.text("'RESERVED'"),
            nullable=False,
        ),
        sa.Column(
            "ttl_seconds",
            sa.Integer(),
            server_default=sa.text("900"),
            nullable=False,
        ),
        sa.Column(
            "window_days",
            sa.Integer(),
            server_default=sa.text("30"),
            nullable=False,
        ),
        sa.Column(
            "reserved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "effective_from",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "active_until",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.Column(
            "active_range",
            postgresql.TSTZRANGE(),
            sa.Computed(
                "tstzrange(effective_from, active_until, '[)')", persisted=True
            ),
            nullable=False,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["rule_set_id"], ["rule_sets.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["rule_set_version_id", "rule_set_id"],
            ["rule_set_versions.id", "rule_set_versions.rule_set_id"],
            name="fk_pr_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["quote_id", "rule_set_id", "rule_set_version_id"],
            [
                "pricing_quotes.id",
                "pricing_quotes.rule_set_id",
                "pricing_quotes.rule_set_version_id",
            ],
            name="fk_pr_quote",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "btrim(customer_id) <> ''", name="chk_pr_customer_nonempty"
        ),
        sa.CheckConstraint("btrim(rule_id) <> ''", name="chk_pr_rule_nonempty"),
        sa.CheckConstraint(
            "branch_id IS NULL OR btrim(branch_id) <> ''",
            name="chk_pr_branch_nonempty",
        ),
        sa.CheckConstraint(
            "order_id IS NULL OR btrim(order_id) <> ''", name="chk_pr_order_nonempty"
        ),
        sa.CheckConstraint(
            "status IN ('RESERVED', 'CONFIRMED', 'RELEASED', 'EXPIRED')",
            name="chk_pr_status_enum",
        ),
        sa.CheckConstraint("ttl_seconds >= 1", name="chk_pr_ttl_pos"),
        sa.CheckConstraint("window_days >= 1", name="chk_pr_window_pos"),
        sa.CheckConstraint(
            "expires_at > reserved_at", name="chk_pr_expires_after_res"
        ),
        sa.CheckConstraint(
            "active_until > effective_from", name="chk_pr_active_range_pos"
        ),
        sa.CheckConstraint(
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
        postgresql.ExcludeConstraint(
            ("rule_set_id", "="),
            ("customer_id", "="),
            ("rule_id", "="),
            ("active_range", "&&"),
            name="excl_redemption_30d_window",
            using="gist",
            where=sa.text("status IN ('RESERVED', 'CONFIRMED')"),
        ),
    )
    op.create_index(
        "idx_pr_cust_active",
        "promotion_redemptions",
        ["rule_set_id", "customer_id", "status", "active_until"],
    )
    op.create_index(
        "idx_pr_expiry",
        "promotion_redemptions",
        ["expires_at"],
        postgresql_where=sa.text("status = 'RESERVED'"),
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION enforce_redemption_insert()
        RETURNS TRIGGER AS $$
        DECLARE
            v_now CONSTANT TIMESTAMPTZ := clock_timestamp();
        BEGIN
            IF NEW.status <> 'RESERVED' THEN
                RAISE EXCEPTION 'initial redemption status must be RESERVED, got % (id=%)',
                    NEW.status, NEW.id
                    USING ERRCODE = '22000';
            END IF;
            IF NEW.order_id IS NOT NULL THEN
                RAISE EXCEPTION 'initial reservation cannot specify order_id (id=%)',
                    NEW.id
                    USING ERRCODE = '22000';
            END IF;

            NEW.reserved_at    := v_now;
            NEW.expires_at     := v_now + make_interval(secs => NEW.ttl_seconds);
            NEW.effective_from := v_now;
            NEW.active_until   := NEW.expires_at;
            NEW.confirmed_at   := NULL;
            NEW.released_at    := NULL;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_promotion_redemptions_insert
            BEFORE INSERT ON promotion_redemptions
            FOR EACH ROW EXECUTE FUNCTION enforce_redemption_insert();

        CREATE OR REPLACE FUNCTION enforce_redemption_state_transition()
        RETURNS TRIGGER AS $$
        DECLARE
            v_now CONSTANT TIMESTAMPTZ := clock_timestamp();
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'promotion_redemptions rows cannot be deleted (id=%)', OLD.id
                    USING ERRCODE = '22000';
            END IF;

            IF OLD.status <> 'RESERVED' THEN
                RAISE EXCEPTION 'terminal redemption state % cannot transition (id=%)',
                    OLD.status, OLD.id
                    USING ERRCODE = '22000';
            END IF;

            IF NEW.id                  IS DISTINCT FROM OLD.id
            OR NEW.rule_set_id         IS DISTINCT FROM OLD.rule_set_id
            OR NEW.rule_set_version_id IS DISTINCT FROM OLD.rule_set_version_id
            OR NEW.quote_id            IS DISTINCT FROM OLD.quote_id
            OR NEW.customer_id         IS DISTINCT FROM OLD.customer_id
            OR NEW.rule_id             IS DISTINCT FROM OLD.rule_id
            OR NEW.branch_id           IS DISTINCT FROM OLD.branch_id
            OR NEW.window_days         IS DISTINCT FROM OLD.window_days
            OR NEW.ttl_seconds         IS DISTINCT FROM OLD.ttl_seconds
            OR NEW.reserved_at         IS DISTINCT FROM OLD.reserved_at
            OR NEW.expires_at          IS DISTINCT FROM OLD.expires_at THEN
                RAISE EXCEPTION 'immutable fields on promotion_redemptions cannot be modified (id=%)',
                    OLD.id
                    USING ERRCODE = '22000';
            END IF;

            IF NEW.order_id IS DISTINCT FROM OLD.order_id THEN
                IF NOT (OLD.order_id IS NULL AND NEW.status = 'CONFIRMED' AND NEW.order_id IS NOT NULL) THEN
                    RAISE EXCEPTION 'order_id cannot be altered outside initial confirmation (id=%)',
                        OLD.id
                        USING ERRCODE = '22000';
                END IF;
            END IF;

            IF NEW.status = 'CONFIRMED' THEN
                IF v_now >= OLD.expires_at THEN
                    RAISE EXCEPTION 'cannot confirm expired redemption (id=%, expires_at=%, now=%)',
                        OLD.id, OLD.expires_at, v_now
                        USING ERRCODE = '22000';
                END IF;
                NEW.confirmed_at   := v_now;
                NEW.released_at    := NULL;
                NEW.effective_from := v_now;
                NEW.active_until   := v_now + make_interval(days => OLD.window_days);
                RETURN NEW;

            ELSIF NEW.status = 'RELEASED' THEN
                NEW.confirmed_at   := NULL;
                NEW.released_at    := v_now;
                NEW.effective_from := OLD.effective_from;
                NEW.active_until   := OLD.active_until;
                RETURN NEW;

            ELSIF NEW.status = 'EXPIRED' THEN
                IF v_now < OLD.expires_at THEN
                    RAISE EXCEPTION 'cannot expire redemption before expires_at (id=%, expires_at=%, now=%)',
                        OLD.id, OLD.expires_at, v_now
                        USING ERRCODE = '22000';
                END IF;
                NEW.confirmed_at   := NULL;
                NEW.released_at    := v_now;
                NEW.effective_from := OLD.effective_from;
                NEW.active_until   := OLD.active_until;
                RETURN NEW;

            ELSE
                RAISE EXCEPTION 'invalid redemption state transition % -> % (id=%)',
                    OLD.status, NEW.status, OLD.id
                    USING ERRCODE = '22000';
            END IF;
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER trg_promotion_redemptions_lifecycle
            BEFORE UPDATE OR DELETE ON promotion_redemptions
            FOR EACH ROW EXECUTE FUNCTION enforce_redemption_state_transition();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS trg_promotion_redemptions_lifecycle ON promotion_redemptions"
    )
    op.execute("DROP FUNCTION IF EXISTS enforce_redemption_state_transition()")
    op.execute(
        "DROP TRIGGER IF EXISTS trg_promotion_redemptions_insert ON promotion_redemptions"
    )
    op.execute("DROP FUNCTION IF EXISTS enforce_redemption_insert()")
    op.drop_index("idx_pr_expiry", table_name="promotion_redemptions")
    op.drop_index("idx_pr_cust_active", table_name="promotion_redemptions")
    op.drop_table("promotion_redemptions")

    op.execute("DROP TRIGGER IF EXISTS trg_pricing_quotes_immutable ON pricing_quotes")
    op.execute("DROP FUNCTION IF EXISTS prevent_quote_mutation()")
    op.drop_index("idx_quotes_created", table_name="pricing_quotes")
    op.drop_index("idx_quotes_version_created", table_name="pricing_quotes")
    op.drop_table("pricing_quotes")

    op.drop_table("rule_set_activations")

    op.execute(
        "DROP TRIGGER IF EXISTS trg_rule_set_versions_immutable ON rule_set_versions"
    )
    op.execute("DROP FUNCTION IF EXISTS prevent_rule_set_version_mutation()")
    op.drop_index("idx_rsv_ruleset_created", table_name="rule_set_versions")
    op.drop_table("rule_set_versions")

    op.drop_table("rule_sets")
