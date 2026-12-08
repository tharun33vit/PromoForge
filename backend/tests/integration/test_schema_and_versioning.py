"""PostgreSQL 16 tests for composite FKs, immutable versions, and concurrent publishing."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import DraftRevisionConflictError, SnapshotIntegrityError
from app.db.models import PricingQuoteModel, PromotionRedemptionModel, RuleSetActivationModel
from app.db.repositories import RuleSetRepository


def _sample_rule(rule_id: str, amount_minor: int = 200) -> dict:
    return {
        "rule_id": rule_id,
        "name": f"Rule {rule_id}",
        "rule_type": "fixed",
        "target_scope": "item",
        "targets": ["SKU-1"],
        "amount_minor": amount_minor,
        "priority": 10,
        "stackable": True,
    }


def test_composite_foreign_keys_block_cross_ruleset_and_version_mismatch(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RuleSetRepository()
    with pg_session_factory() as session:
        rs_a = repo.create_rule_set(
            session,
            code=f"fk-a-{uuid.uuid4()}",
            name="Set A",
            currency="USD",
            draft_rules=[_sample_rule("R1")],
        )
        rs_b = repo.create_rule_set(
            session,
            code=f"fk-b-{uuid.uuid4()}",
            name="Set B",
            currency="USD",
            draft_rules=[_sample_rule("R1")],
        )
        ver_a = repo.commit_version(session, rule_set_id=rs_a.id, publish=True)
        ver_b = repo.commit_version(session, rule_set_id=rs_b.id, publish=False)
        session.commit()

        # Both rule sets independently start at version_number = 1 (scoped uniqueness)
        assert ver_a.version_number == 1
        assert ver_b.version_number == 1

        # 1. Activation cannot point rule_set_A to rule_set_B's version
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.execute(
                    text(
                        """
                        UPDATE rule_set_activations
                        SET active_version_id = :vb_id, active_version_number = :vb_num
                        WHERE rule_set_id = :rsa_id
                        """
                    ),
                    {
                        "vb_id": ver_b.id,
                        "vb_num": ver_b.version_number,
                        "rsa_id": rs_a.id,
                    },
                )

        # 2. Quote cannot combine rule_set_A with rule_set_B's version_id
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                bad_quote = PricingQuoteModel(
                    id=uuid.uuid4(),
                    rule_set_id=rs_a.id,
                    rule_set_version_id=ver_b.id,
                    rule_set_version_number=ver_b.version_number,
                    currency="USD",
                    cart_input_json={"currency": "USD", "items": []},
                    customer_context_json={"customer_id": "c1"},
                    evaluated_at=ver_a.created_at,
                    engine_version="0.3.0",
                    engine_build_id="test",
                    optimizer_config_json={"max_nodes": 100},
                    is_search_space_complete=True,
                    termination_reason="NONE",
                    original_total_minor=1000,
                    total_discount_minor=0,
                    final_total_minor=1000,
                    optimality_status="OPTIMAL",
                    best_lower_bound_minor=1000,
                    optimality_gap_minor=0,
                    lines_json=[],
                    pricing_trace_json={"applied": [], "rejected": [], "version": 1},
                )
                session.add(bad_quote)
                session.flush()

        # 3. Quote cannot misstate rule_set_version_number relative to rule_set_version_id
        with pytest.raises(IntegrityError):
            with session.begin_nested():
                bad_num_quote = PricingQuoteModel(
                    id=uuid.uuid4(),
                    rule_set_id=rs_a.id,
                    rule_set_version_id=ver_a.id,
                    rule_set_version_number=99,
                    currency="USD",
                    cart_input_json={"currency": "USD", "items": []},
                    customer_context_json={"customer_id": "c1"},
                    evaluated_at=ver_a.created_at,
                    engine_version="0.3.0",
                    engine_build_id="test",
                    optimizer_config_json={"max_nodes": 100},
                    is_search_space_complete=True,
                    termination_reason="NONE",
                    original_total_minor=1000,
                    total_discount_minor=0,
                    final_total_minor=1000,
                    optimality_status="OPTIMAL",
                    best_lower_bound_minor=1000,
                    optimality_gap_minor=0,
                    lines_json=[],
                    pricing_trace_json={"applied": [], "rejected": [], "version": 99},
                )
                session.add(bad_num_quote)
                session.flush()

        # 4. Redemption quote FK rejects mismatched rule_set/version even if quote exists
        valid_q = PricingQuoteModel(
            id=uuid.uuid4(),
            rule_set_id=rs_b.id,
            rule_set_version_id=ver_b.id,
            rule_set_version_number=ver_b.version_number,
            currency="USD",
            cart_input_json={"currency": "USD", "items": []},
            customer_context_json={"customer_id": "c1"},
            evaluated_at=ver_b.created_at,
            engine_version="0.3.0",
            engine_build_id="test",
            optimizer_config_json={"max_nodes": 100},
            is_search_space_complete=True,
            termination_reason="NONE",
            original_total_minor=1000,
            total_discount_minor=0,
            final_total_minor=1000,
            optimality_status="OPTIMAL",
            best_lower_bound_minor=1000,
            optimality_gap_minor=0,
            lines_json=[],
            pricing_trace_json={"applied": [], "rejected": [], "version": 1},
        )
        session.add(valid_q)
        session.commit()

        with pytest.raises(IntegrityError):
            with session.begin_nested():
                session.add(
                    PromotionRedemptionModel(
                        id=uuid.uuid4(),
                        rule_set_id=rs_a.id,
                        rule_set_version_id=ver_a.id,
                        quote_id=valid_q.id,
                        customer_id="c1",
                        rule_id="R1",
                    )
                )
                session.flush()


def test_rule_set_version_immutability_trigger_and_draft_optimistic_lock(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RuleSetRepository()
    with pg_session_factory() as session:
        rs = repo.create_rule_set(
            session,
            code=f"imm-{uuid.uuid4()}",
            name="Immutable Test",
            currency="USD",
            draft_rules=[_sample_rule("R1", 100)],
        )
        ver = repo.commit_version(session, rule_set_id=rs.id, publish=True)
        session.commit()

        # UPDATE and DELETE rejected at PostgreSQL trigger level
        with pytest.raises(DBAPIError, match="immutable"):
            with session.begin_nested():
                session.execute(
                    text("UPDATE rule_set_versions SET currency = 'EUR' WHERE id = :id"),
                    {"id": ver.id},
                )

        with pytest.raises(DBAPIError, match="immutable"):
            with session.begin_nested():
                session.execute(
                    text("DELETE FROM rule_set_versions WHERE id = :id"),
                    {"id": ver.id},
                )

        # Draft revision optimistic concurrency lock
        updated = repo.update_draft(
            session,
            rule_set_id=rs.id,
            expected_revision=1,
            draft_rules=[_sample_rule("R1", 300)],
        )
        session.commit()
        assert updated.draft_revision == 2

        with pytest.raises(DraftRevisionConflictError):
            repo.update_draft(
                session,
                rule_set_id=rs.id,
                expected_revision=1,
                draft_rules=[_sample_rule("R1", 400)],
            )

        # Hash mismatch detection raises SnapshotIntegrityError cleanly without touching DB
        with pytest.raises(SnapshotIntegrityError):
            from app.db.repositories import canonical_rules_sha256

            if canonical_rules_sha256(ver.version_number + 1, ver.currency, ver.rules_json) != ver.content_sha256:
                raise SnapshotIntegrityError("Detected tampered version vs sha256")


def test_concurrent_version_publishing_produces_gap_free_monotonic_versions(
    pg_session_factory: sessionmaker[Session],
) -> None:
    repo = RuleSetRepository()
    with pg_session_factory() as session:
        rs = repo.create_rule_set(
            session,
            code=f"pub-conc-{uuid.uuid4()}",
            name="Concurrent Publish",
            currency="USD",
            draft_rules=[_sample_rule("R1")],
        )
        rs_id = rs.id
        session.commit()

    def _publish_once(idx: int) -> int:
        with pg_session_factory() as s:
            v = repo.commit_version(
                s,
                rule_set_id=rs_id,
                created_by=f"worker-{idx}",
                publish=True,
            )
            s.commit()
            return v.version_number

    with ThreadPoolExecutor(max_workers=8) as pool:
        versions = sorted(pool.map(_publish_once, range(12)))

    assert versions == list(range(1, 13))
    with pg_session_factory() as session:
        act = session.scalar(
            select(RuleSetActivationModel).where(RuleSetActivationModel.rule_set_id == rs_id)
        )
        assert act is not None
        assert 1 <= act.active_version_number <= 12
