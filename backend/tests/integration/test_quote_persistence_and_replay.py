"""PostgreSQL 16 integration tests for quote immutability and historical replay verification."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from app.db.repositories import (
    PersistedOptimizerConfig,
    QuoteRepository,
    RedemptionRepository,
    RuleSetRepository,
)
from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import OptimalityStatus
from app.engine.optimizer import SearchBudget, optimize_pricing


def _build_replay_fixture_rules(valid_until: datetime) -> list[dict]:
    return [
        {
            "rule_id": "X-BXGY",
            "name": "B2G1 Shirt-Cap",
            "rule_type": "buy_x_get_y",
            "buy_scope": "item",
            "buy_targets": ["shirt"],
            "buy_quantity": 2,
            "get_scope": "item",
            "get_targets": ["cap"],
            "get_quantity": 1,
            "priority": 10,
            "stackable": False,
        },
        {
            "rule_id": "Y-40PCT",
            "name": "40% off shirts",
            "rule_type": "percentage",
            "target_scope": "item",
            "targets": ["shirt"],
            "percent_bps": 4000,
            "priority": 5,
            "stackable": False,
            "customer_eligibility": {"once_per_30_days": True},
            "validity": {
                "active": True,
                "valid_until": valid_until.isoformat(),
            },
        },
    ]


def test_quote_immutability_and_exact_replay_across_version_publish_and_redemption(
    pg_session_factory: sessionmaker[Session],
) -> None:
    rs_repo = RuleSetRepository()
    q_repo = QuoteRepository(rs_repo)
    red_repo = RedemptionRepository()

    eval_time = datetime(2026, 8, 3, 12, 0, tzinfo=timezone.utc)
    valid_until = datetime(2026, 8, 4, 23, 59, tzinfo=timezone.utc)
    customer_id = f"replay-cust-{uuid.uuid4()}"

    cart = Cart(
        currency="USD",
        items=(
            CartItem(line_id="L1", sku="shirt", category="apparel", quantity=2, unit_price_minor=2000),
            CartItem(line_id="L2", sku="cap", category="acc", quantity=1, unit_price_minor=1000),
        ),
    )

    with pg_session_factory() as session:
        rs = rs_repo.create_rule_set(
            session,
            code=f"replay-{uuid.uuid4()}",
            name="Replay Set",
            currency="USD",
            draft_rules=_build_replay_fixture_rules(valid_until),
        )
        v1 = rs_repo.commit_version(session, rule_set_id=rs.id, publish=True)
        session.commit()

        _, _, index_v1 = rs_repo.get_active_snapshot(session, code=rs.code)
        cust_ctx = CustomerContext(customer_id=customer_id, monthly_visit_count=1)
        cfg = PersistedOptimizerConfig(max_nodes=10_000, max_time_ms=None)
        res = optimize_pricing(
            cart,
            index_v1,
            cust_ctx,
            eval_time,
            budget=SearchBudget(max_nodes=cfg.max_nodes),
        )
        assert res.optimal_final_total_minor == 3400
        saved = q_repo.save_quote(
            session,
            rule_set_id=rs.id,
            rule_set_version_id=v1.id,
            cart=cart,
            customer=cust_ctx,
            evaluated_at=eval_time,
            optimizer_result=res,
            config=cfg,
        )
        session.commit()

        # 1. Immutability trigger rejects UPDATE or DELETE on pricing_quotes
        with pytest.raises(DBAPIError, match="immutable"):
            with session.begin_nested():
                session.execute(
                    text("UPDATE pricing_quotes SET final_total_minor = 0 WHERE id = :id"),
                    {"id": saved.id},
                )
        with pytest.raises(DBAPIError, match="immutable"):
            with session.begin_nested():
                session.execute(
                    text("DELETE FROM pricing_quotes WHERE id = :id"),
                    {"id": saved.id},
                )

        # 2. Mutate live world: redeem Y-40PCT AND publish v2 without Y-40PCT
        hold = red_repo.reserve(
            session,
            rule_set_id=rs.id,
            rule_set_version_id=v1.id,
            customer_id=customer_id,
            rule_id="Y-40PCT",
            quote_id=saved.id,
        )
        red_repo.confirm(session, redemption_id=hold.id, order_id="ORD-REPLAY-1")
        rs_repo.update_draft(
            session,
            rule_set_id=rs.id,
            expected_revision=rs.draft_revision,
            draft_rules=[_build_replay_fixture_rules(valid_until)[0]],
        )
        v2 = rs_repo.commit_version(session, rule_set_id=rs.id, publish=True)
        assert v2.version_number == 2
        session.commit()

        # 3. Replay Q1: must use v1, historical customer context, and historical evaluated_at
        replay = q_repo.verify_and_replay_quote(session, saved.id)
        assert replay.verification_status == "REPLAY_EXACT_MATCH"
        assert replay.rule_set_version_number == 1
        assert replay.quote.final_total_minor == 3400
        assert replay.recomputed_quote is not None
        assert replay.recomputed_quote.trace == replay.quote.trace


def test_replay_respects_time_limit_and_engine_build_mismatch_without_overwriting_quote(
    pg_session_factory: sessionmaker[Session],
) -> None:
    rs_repo = RuleSetRepository()
    q_repo = QuoteRepository(rs_repo)
    eval_time = datetime.now(timezone.utc)
    cart = Cart(
        currency="USD",
        items=tuple(
            CartItem(line_id=f"L{i}", sku=f"sku{i}", category="cat", quantity=1, unit_price_minor=1000)
            for i in range(6)
        ),
    )
    rules = [
        {
            "rule_id": f"R{i}",
            "name": f"Fix {i}",
            "rule_type": "fixed",
            "target_scope": "category",
            "targets": ["cat"],
            "amount_minor": 100 + i,
            "priority": i,
            "stackable": True,
        }
        for i in range(8)
    ]

    with pg_session_factory() as session:
        rs = rs_repo.create_rule_set(
            session,
            code=f"rpl-meta-{uuid.uuid4()}",
            name="Replay Meta",
            currency="USD",
            draft_rules=rules,
        )
        v1 = rs_repo.commit_version(session, rule_set_id=rs.id, publish=True)
        _, _, idx = rs_repo.get_active_snapshot(session, code=rs.code)
        cust = CustomerContext(customer_id="c-meta")

        # Deterministic NODE_LIMIT replay is eligible for exact recomputation
        cfg_node = PersistedOptimizerConfig(max_nodes=2, max_time_ms=None)
        res_node = optimize_pricing(
            cart, idx, cust, eval_time, budget=SearchBudget(max_nodes=2), enable_decomposition=False
        )
        assert res_node.quote.optimization is not None
        assert res_node.quote.optimization.optimality_status == OptimalityStatus.BUDGET_EXHAUSTED
        q_node = q_repo.save_quote(
            session,
            rule_set_id=rs.id,
            rule_set_version_id=v1.id,
            cart=cart,
            customer=cust,
            evaluated_at=eval_time,
            optimizer_result=res_node,
            config=cfg_node,
        )

        # Tiny max_time_ms forces TIME_LIMIT interruption
        cfg_time = PersistedOptimizerConfig(max_nodes=10_000, max_time_ms=0.0001)
        res_time = optimize_pricing(
            cart, idx, cust, eval_time, budget=SearchBudget(max_nodes=10_000, max_time_ms=0.0001)
        )
        q_time = q_repo.save_quote(
            session,
            rule_set_id=rs.id,
            rule_set_version_id=v1.id,
            cart=cart,
            customer=cust,
            evaluated_at=eval_time,
            optimizer_result=res_time,
            config=cfg_time,
        )
        session.commit()

        r_node = q_repo.verify_and_replay_quote(session, q_node.id)
        assert r_node.termination_reason == "NODE_LIMIT"
        assert r_node.verification_status == "REPLAY_EXACT_MATCH"

        r_time = q_repo.verify_and_replay_quote(session, q_time.id)
        assert r_time.termination_reason == "TIME_LIMIT"
        assert r_time.verification_status == "STORED_SNAPSHOT_VERIFIED_TIME_LIMITED"
        assert r_time.recomputed_quote is None
        assert r_time.quote.final_total_minor == q_time.final_total_minor

        # Engine version mismatch check
        r_ver_mismatch = q_repo.verify_and_replay_quote(
            session, q_node.id, current_engine_version="9.9.9"
        )
        assert r_ver_mismatch.verification_status == "STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH"
        assert r_ver_mismatch.recomputed_quote is None

        # Engine build_id mismatch check (Safeguard 3)
        r_build_mismatch = q_repo.verify_and_replay_quote(
            session, q_node.id, current_build_id="deadbeef" * 8
        )
        assert r_build_mismatch.verification_status == "STORED_SNAPSHOT_VERIFIED_BUILD_MISMATCH"
        assert r_build_mismatch.recomputed_quote is None
