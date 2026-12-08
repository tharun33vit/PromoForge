"""PostgreSQL 16 integration tests for Phase 5B services, cache, and race recovery."""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import (
    CartValidationError,
    CurrencyMismatchError,
    DraftRevisionConflictError,
    NotFoundError,
    RedemptionConflictError,
    ReservationExpiredError,
    ReservationStateError,
    RuleValidationError,
    SnapshotIntegrityError,
)
from app.db.models import PricingQuoteModel, PromotionRedemptionModel
from app.db.repositories.redemptions import RedemptionRepository
from app.domain.cart import Cart, CartItem
from app.domain.pricing import OptimalityStatus
from app.services import (
    PricingService,
    QuoteService,
    RedemptionService,
    RuleSetService,
    RuleSetSnapshotCache,
)


def _rule_fixed(
    rule_id: str,
    amount: int,
    *,
    once_30d: bool = False,
    stackable: bool = False,
) -> dict:
    return {
        "rule_id": rule_id,
        "name": f"Rule {rule_id}",
        "rule_type": "fixed",
        "target_scope": "item",
        "targets": ["shirt"],
        "amount_minor": amount,
        "stackable": stackable,
        "customer_eligibility": {"once_per_30_days": once_30d},
    }


def _sample_cart(currency: str = "USD", price: int = 2000) -> Cart:
    return Cart(
        currency=currency,
        items=(
            CartItem(
                line_id="L1",
                sku="shirt",
                category="apparel",
                quantity=1,
                unit_price_minor=price,
            ),
        ),
    )


class TestRuleSetServiceIntegration:
    def test_crud_optimistic_lock_publish_cache_refresh_and_failed_publish_isolation(
        self, pg_session_factory: sessionmaker[Session]
    ) -> None:
        cache = RuleSetSnapshotCache(pg_session_factory, refresh_interval_seconds=60.0)
        svc = RuleSetService(pg_session_factory, snapshot_cache=cache)

        code = f"svc-rs-{uuid.uuid4()}"
        created = svc.create_rule_set(
            code=code,
            name="Initial Name",
            currency="USD",
            draft_rules=[_rule_fixed("R1", 250)],
        )
        rs_id = created.rule_set.id
        assert created.rule_set.draft_revision == 1
        assert created.active_version is None

        assert svc.get_rule_set_by_id(rs_id).rule_set.code == code
        assert svc.get_rule_set_by_code(code).rule_set.id == rs_id

        updated = svc.update_draft(
            rule_set_id=rs_id,
            expected_revision=1,
            draft_rules=[_rule_fixed("R1", 400)],
            name="Updated Name",
        )
        assert updated.rule_set.draft_revision == 2
        assert updated.rule_set.name == "Updated Name"

        with pytest.raises(DraftRevisionConflictError):
            svc.update_draft(
                rule_set_id=rs_id,
                expected_revision=1,
                draft_rules=[_rule_fixed("R1", 999)],
            )

        # Publish v1 -> populates snapshot cache automatically
        pub1 = svc.publish_draft(rule_set_id=rs_id, published_by="alice")
        assert pub1.version.version_number == 1
        assert pub1.activation.active_version_id == pub1.version.id
        cached_v1 = cache.peek_by_id(rs_id)
        assert cached_v1 is not None and cached_v1.version_number == 1
        assert cached_v1.rules[0].amount_minor == 400  # type: ignore[attr-defined]

        # Failed publish (nonexistent version ID) must preserve cached v1
        with pytest.raises(NotFoundError):
            svc.publish_version(
                rule_set_id=rs_id,
                version_id=uuid.uuid4(),
                published_by="bob",
            )
        assert cache.peek_by_id(rs_id) is cached_v1

        # Publish v2 -> cache swaps atomically to v2; previous pinned reference stays v1
        svc.update_draft(
            rule_set_id=rs_id,
            expected_revision=2,
            draft_rules=[_rule_fixed("R2", 700)],
        )
        pub2 = svc.publish_draft(rule_set_id=rs_id, published_by="alice")
        assert pub2.version.version_number == 2
        cached_v2 = cache.peek_by_id(rs_id)
        assert cached_v2 is not None and cached_v2.version_number == 2
        assert cached_v1.version_number == 1

        # Version history and active lookup
        history = svc.list_versions(rule_set_id=rs_id, limit=1, offset=0)
        assert history.total == 2
        assert len(history.versions) == 1
        assert history.versions[0].version_number == 2

        active_bundle = svc.get_active_version_by_code(code)
        assert active_bundle.version.id == pub2.version.id
        assert active_bundle.snapshot.rules[0].rule_id == "R2"

        # Republish v1 explicitly -> cache refreshes back to v1
        svc.publish_version(
            rule_set_id=rs_id,
            version_id=pub1.version.id,
            published_by="rollback-op",
        )
        assert cache.peek_by_id(rs_id) is not None
        assert cache.peek_by_id(rs_id).version_number == 1  # type: ignore[union-attr]

        summary = cache.refresh_all()
        assert rs_id in summary.refreshed_rule_set_ids
        assert not summary.failed_rule_sets


class TestPricingAndQuoteServiceIntegration:
    def test_pricing_service_db_connection_released_before_optimization_and_replay_isolation(
        self, pg_engine, pg_session_factory: sessionmaker[Session]
    ) -> None:
        cache = RuleSetSnapshotCache(pg_session_factory, refresh_interval_seconds=60.0)
        rs_svc = RuleSetService(pg_session_factory, snapshot_cache=cache)
        pricing_svc = PricingService(pg_session_factory, snapshot_cache=cache)
        quote_svc = QuoteService(pg_session_factory)
        red_svc = RedemptionService(pg_session_factory)

        code = f"price-pg-{uuid.uuid4()}"
        rs = rs_svc.create_rule_set(
            code=code,
            name="Pricing Test",
            currency="USD",
            draft_rules=[
                _rule_fixed("PROMO30", 500, once_30d=True),
                _rule_fixed("ALWAYS", 100, once_30d=False, stackable=True),
            ],
        )
        rs_svc.publish_draft(rule_set_id=rs.rule_set.id, published_by="tester")

        # Instrument real SQLAlchemy Engine connection pool checkout/checkin around optimize_pricing
        checked_out_conns = 0
        lock = threading.Lock()
        events: list[tuple[str, int]] = []

        def _on_checkout(dbapi_conn, conn_record, conn_proxy) -> None:
            nonlocal checked_out_conns
            with lock:
                checked_out_conns += 1
                events.append(("checkout", checked_out_conns))

        def _on_checkin(dbapi_conn, conn_record) -> None:
            nonlocal checked_out_conns
            with lock:
                checked_out_conns -= 1
                events.append(("checkin", checked_out_conns))

        event.listen(pg_engine, "checkout", _on_checkout)
        event.listen(pg_engine, "checkin", _on_checkin)
        try:
            from app.engine import optimizer as opt_mod

            real_optimize = opt_mod.optimize_pricing
            conns_during_opt: list[int] = []

            def _spy_opt(*args, **kwargs):
                with lock:
                    conns_during_opt.append(checked_out_conns)
                    events.append(("optimize_enter", checked_out_conns))
                # Concurrently publish v2 while optimization is mid-flight to prove snapshot pinning!
                rs_svc.update_draft(
                    rule_set_id=rs.rule_set.id,
                    expected_revision=1,
                    draft_rules=[_rule_fixed("ALWAYS", 900, once_30d=False)],
                )
                rs_svc.publish_draft(rule_set_id=rs.rule_set.id, published_by="midflight")
                with lock:
                    # Publish checked in its own connection before optimization continues
                    events.append(("optimize_mid", checked_out_conns))
                return real_optimize(*args, **kwargs)

            with patch("app.services.pricing.optimize_pricing", side_effect=_spy_opt):
                eval_ts = datetime(2026, 8, 15, 9, 0, tzinfo=timezone.utc)
                res1 = pricing_svc.price_cart(
                    cart=_sample_cart("USD", 2000),
                    customer_id="cust-1",
                    rule_set_code=code,
                    evaluated_at=eval_ts,
                )
        finally:
            event.remove(pg_engine, "checkout", _on_checkout)
            event.remove(pg_engine, "checkin", _on_checkin)

        assert conns_during_opt == [0]
        assert res1.quote.rule_set_version == 1
        assert res1.quote.final_total_minor == 1400  # 2000 - 500 - 100 from pinned v1
        assert res1.quote_row.evaluated_at == eval_ts

        # QuoteService retrieves verified historical v1 quote and replays v1 even though active is v2!
        retrieved = quote_svc.get_quote(res1.quote_row.id)
        assert retrieved.quote.final_total_minor == 1400
        assert retrieved.quote_row.rule_set_version_number == 1

        replay = quote_svc.replay_quote(res1.quote_row.id)
        assert replay.verification_status == "REPLAY_EXACT_MATCH"
        assert replay.rule_set_version_number == 1
        assert replay.quote.final_total_minor == 1400

        # Mismatch & TIME_LIMIT branches via QuoteService
        assert (
            quote_svc.replay_quote(
                res1.quote_row.id, current_engine_version="0.0.1-old"
            ).verification_status
            == "STORED_SNAPSHOT_VERIFIED_ENGINE_MISMATCH"
        )
        assert (
            quote_svc.replay_quote(
                res1.quote_row.id, current_build_id="other-build"
            ).verification_status
            == "STORED_SNAPSHOT_VERIFIED_BUILD_MISMATCH"
        )
        ticks = iter([100.0, 101.0, 102.0, 103.0, 104.0, 105.0])
        with patch("time.perf_counter", side_effect=lambda: next(ticks, 110.0)):
            tl_res = pricing_svc.price_cart(
                cart=_sample_cart("USD", 2000),
                customer_id="cust-tl",
                rule_set_code=code,
                max_time_ms=1.0,
            )
        assert tl_res.quote_row.termination_reason == "TIME_LIMIT"
        tl_replay = quote_svc.replay_quote(tl_res.quote_row.id)
        assert tl_replay.verification_status == "STORED_SNAPSHOT_VERIFIED_TIME_LIMITED"
        assert tl_replay.quote == tl_res.quote

        # Next request picks up v2 AND incomplete optimization budget=1 preserves incomplete metadata cleanly
        rs_svc.update_draft(
            rule_set_id=rs.rule_set.id,
            expected_revision=2,
            draft_rules=[
                _rule_fixed("PROMO30", 500, once_30d=True),
                _rule_fixed("EXTRA", 200, once_30d=False),
            ],
        )
        rs_svc.publish_draft(rule_set_id=rs.rule_set.id, published_by="tester")
        hold = red_svc.reserve(rule_set_code=code, customer_id="cust-1", rule_id="PROMO30")
        assert hold.status == "RESERVED"

        # Now PROMO30 is excluded by 30d eligibility for cust-1
        res2 = pricing_svc.price_cart(
            cart=_sample_cart("USD", 2000),
            customer_id="cust-1",
            rule_set_code=code,
        )
        assert res2.quote.rule_set_version == 3
        assert res2.quote.final_total_minor == 1800
        assert {a.rule for a in res2.quote.trace.applied} == {"EXTRA"}
        assert res2.quote_row.optimality_status == OptimalityStatus.OPTIMAL.value

        # Force incomplete node budget cleanly
        big_cart = Cart(
            currency="USD",
            items=tuple(
                CartItem(line_id=f"L{i}", sku="shirt", category="app", quantity=1, unit_price_minor=1000)
                for i in range(4)
            ),
        )
        incomplete = pricing_svc.price_cart(
            cart=big_cart,
            customer_id="cust-fresh",
            rule_set_code=code,
            max_nodes=1,
            enable_decomposition=False,
        )
        assert incomplete.quote.optimization is not None
        assert incomplete.quote.optimization.optimality_status == OptimalityStatus.BUDGET_EXHAUSTED
        assert incomplete.quote_row.termination_reason == "NODE_LIMIT"

        # Error cases
        with pytest.raises(NotFoundError):
            pricing_svc.price_cart(cart=_sample_cart(), customer_id="c1", rule_set_code=f"missing-{uuid.uuid4()}")
        with pytest.raises(CurrencyMismatchError):
            pricing_svc.price_cart(cart=_sample_cart("EUR", 2000), customer_id="c1", rule_set_code=code)
        with pytest.raises(NotFoundError):
            quote_svc.get_quote(uuid.uuid4())


class TestRedemptionServiceAndRaceRecoveryIntegration:
    def _create_30d_ruleset(
        self, rs_svc: RuleSetService, suffix: str
    ) -> tuple[str, uuid.UUID, uuid.UUID]:
        code = f"red-svc-{suffix}-{uuid.uuid4()}"
        rs = rs_svc.create_rule_set(
            code=code,
            name="Redemption Rule Set",
            currency="USD",
            draft_rules=[_rule_fixed("PROMO30", 400, once_30d=True)],
        )
        pub = rs_svc.publish_draft(rule_set_id=rs.rule_set.id, published_by="tester")
        return code, rs.rule_set.id, pub.version.id

    def test_reserve_confirm_release_conflict_cross_ruleset_and_quote_binding(
        self, pg_session_factory: sessionmaker[Session]
    ) -> None:
        cache = RuleSetSnapshotCache(pg_session_factory)
        rs_svc = RuleSetService(pg_session_factory, snapshot_cache=cache)
        pricing_svc = PricingService(pg_session_factory, snapshot_cache=cache)
        red_svc = RedemptionService(pg_session_factory, default_ttl_seconds=60)

        code_a, rs_a_id, _ = self._create_30d_ruleset(rs_svc, "A")
        code_b, rs_b_id, _ = self._create_30d_ruleset(rs_svc, "B")

        quoted = pricing_svc.price_cart(
            cart=_sample_cart("USD", 1500),
            customer_id="cust-rc",
            rule_set_code=code_a,
        )
        hold = red_svc.reserve(
            rule_set_code=code_a,
            customer_id="cust-rc",
            rule_id="PROMO30",
            quote_id=quoted.quote_row.id,
        )
        assert hold.status == "RESERVED"
        assert hold.order_id is None
        assert hold.quote_id == quoted.quote_row.id

        # Duplicate reservation raises RedemptionConflictError
        with pytest.raises(RedemptionConflictError):
            red_svc.reserve(rule_set_code=code_a, customer_id="cust-rc", rule_id="PROMO30")

        # Confirm binds order_id once
        confirmed = red_svc.confirm(redemption_id=hold.id, order_id="ORD-100")
        assert confirmed.status == "CONFIRMED"
        assert confirmed.order_id == "ORD-100"
        assert confirmed.confirmed_at is not None

        # Confirmed 30d window blocks subsequent reserve in ruleset A
        with pytest.raises(RedemptionConflictError):
            red_svc.reserve(rule_set_code=code_a, customer_id="cust-rc", rule_id="PROMO30")
        assert red_svc.get_active_redeemed_rule_ids(rule_set_id=rs_a_id, customer_id="cust-rc") == frozenset({"PROMO30"})

        # Cross-ruleset isolation: ruleset B succeeds independently
        hold_b = red_svc.reserve(rule_set_code=code_b, customer_id="cust-rc", rule_id="PROMO30")
        released_b = red_svc.release(redemption_id=hold_b.id)
        assert released_b.status == "RELEASED"
        assert red_svc.get_redemption(hold_b.id).released_at is not None

    def test_expiry_recovery_reacquires_lock_and_does_not_overwrite_concurrent_release_or_confirm(
        self, pg_session_factory: sessionmaker[Session]
    ) -> None:
        rs_svc = RuleSetService(pg_session_factory)
        red_svc = RedemptionService(pg_session_factory)
        repo = RedemptionRepository()

        code, _, _ = self._create_30d_ruleset(rs_svc, "race")

        # Case 1: Hold expires -> confirm() rolls back, reacquires lock in fresh session, updates RESERVED -> EXPIRED, raises 409 ReservationExpiredError
        hold_exp = red_svc.reserve(
            rule_set_code=code,
            customer_id="cust-exp",
            rule_id="PROMO30",
            ttl_seconds=1,
        )
        time.sleep(1.25)
        with pytest.raises(ReservationExpiredError):
            red_svc.confirm(redemption_id=hold_exp.id, order_id="ORD-LATE")
        row_exp = red_svc.get_redemption(hold_exp.id)
        assert row_exp.status == "EXPIRED"
        assert row_exp.order_id is None

        # Case 2: Concurrent release wins between rollback and recovery cleanup!
        # Simulate confirm hitting 0 updated rows on session_A, then BEFORE cleanup runs on fresh session, session_B releases it.
        hold_rel = red_svc.reserve(
            rule_set_code=code,
            customer_id="cust-rel-race",
            rule_id="PROMO30",
            ttl_seconds=60,
        )
        entered_cleanup = threading.Event()
        release_done = threading.Event()
        real_expire = repo._expire_stale_and_read_status

        def _coordinated_expire(cleanup_session, **kwargs):
            entered_cleanup.set()
            assert release_done.wait(timeout=5.0)
            return real_expire(cleanup_session, **kwargs)

        def _confirm_with_stale_clock() -> None:
            with pg_session_factory() as s_conf:
                repo.confirm(
                    s_conf,
                    redemption_id=hold_rel.id,
                    order_id="ORD-REL-RACE",
                    session_factory=pg_session_factory,
                )

        with patch.object(repo, "_expire_stale_and_read_status", side_effect=_coordinated_expire):
            with patch(
                "app.db.repositories.redemptions.func.clock_timestamp",
                return_value=datetime(2099, 1, 1, tzinfo=timezone.utc),
            ):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut = pool.submit(_confirm_with_stale_clock)
                    assert entered_cleanup.wait(timeout=5.0)
                    red_svc.release(redemption_id=hold_rel.id)
                    release_done.set()
                    with pytest.raises(ReservationStateError, match="RELEASED"):
                        fut.result(timeout=5.0)

        assert red_svc.get_redemption(hold_rel.id).status == "RELEASED"

        # Case 3: Concurrent confirm race: two confirmations on same hold -> one CONFIRMED, second raises ReservationStateError and preserves order_id
        hold_cc = red_svc.reserve(
            rule_set_code=code,
            customer_id="cust-cc",
            rule_id="PROMO30",
            ttl_seconds=60,
        )
        barrier = threading.Barrier(2)

        def _confirm_worker(ord_id: str) -> str:
            barrier.wait(timeout=5.0)
            try:
                red_svc.confirm(redemption_id=hold_cc.id, order_id=ord_id)
                return f"OK:{ord_id}"
            except ReservationStateError:
                return f"STATE_CONFLICT:{ord_id}"

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_confirm_worker, "ORD-WINNER-1")
            f2 = pool.submit(_confirm_worker, "ORD-WINNER-2")
            outcomes = sorted([f1.result(timeout=5.0), f2.result(timeout=5.0)])

        ok_outcomes = [o for o in outcomes if o.startswith("OK:")]
        conflict_outcomes = [o for o in outcomes if o.startswith("STATE_CONFLICT:")]
        assert len(ok_outcomes) == 1
        assert len(conflict_outcomes) == 1
        winner_order = ok_outcomes[0].split(":", 1)[1]
        final_row = red_svc.get_redemption(hold_cc.id)
        assert final_row.status == "CONFIRMED"
        assert final_row.order_id == winner_order

        # Case 4: Trigger-raised expiry exception (trigger_failed=True) followed by concurrent release before cleanup!
        hold_trig = red_svc.reserve(
            rule_set_code=code,
            customer_id="cust-trig-rel",
            rule_id="PROMO30",
            ttl_seconds=1,
        )
        time.sleep(1.25)
        entered_trig_cleanup = threading.Event()
        trig_release_done = threading.Event()
        real_expire2 = repo._expire_stale_and_read_status

        def _coordinated_trig_expire(cleanup_session, **kwargs):
            entered_trig_cleanup.set()
            assert trig_release_done.wait(timeout=5.0)
            return real_expire2(cleanup_session, **kwargs)

        def _confirm_hitting_trigger() -> None:
            with pg_session_factory() as s_trig:
                repo.confirm(
                    s_trig,
                    redemption_id=hold_trig.id,
                    order_id="ORD-TRIG-RACE",
                    session_factory=pg_session_factory,
                )

        with patch.object(repo, "_expire_stale_and_read_status", side_effect=_coordinated_trig_expire):
            # Force WHERE expires_at > clock_timestamp() to match so PostgreSQL trigger detects real expiry & raises DBAPIError!
            with patch(
                "app.db.repositories.redemptions.func.clock_timestamp",
                return_value=hold_trig.reserved_at,
            ):
                with ThreadPoolExecutor(max_workers=2) as pool:
                    fut_t = pool.submit(_confirm_hitting_trigger)
                    assert entered_trig_cleanup.wait(timeout=5.0)
                    red_svc.release(redemption_id=hold_trig.id)
                    trig_release_done.set()
                    with pytest.raises(ReservationStateError, match="RELEASED"):
                        fut_t.result(timeout=5.0)

        assert red_svc.get_redemption(hold_trig.id).status == "RELEASED"

    def test_redemption_quote_customer_binding_and_pricing_eligibility_lifecycle(
        self, pg_session_factory: sessionmaker[Session]
    ) -> None:
        cache = RuleSetSnapshotCache(pg_session_factory)
        rs_svc = RuleSetService(pg_session_factory, snapshot_cache=cache)
        pricing_svc = PricingService(pg_session_factory, snapshot_cache=cache)
        quote_svc = QuoteService(pg_session_factory)
        red_svc = RedemptionService(pg_session_factory, default_ttl_seconds=60)

        code_a, _, _ = self._create_30d_ruleset(rs_svc, "bindA")
        code_b, _, _ = self._create_30d_ruleset(rs_svc, "bindB")

        # Pricing before reserve applies PROMO30 (2000 - 400 = 1600)
        q_owner = pricing_svc.price_cart(
            cart=_sample_cart("USD", 2000),
            customer_id="cust-owner",
            rule_set_code=code_a,
        )
        assert q_owner.quote.final_total_minor == 1600

        # Mismatched customer on quote_id is rejected explicitly
        with pytest.raises(CartValidationError, match="belongs to customer"):
            red_svc.reserve(
                rule_set_code=code_a,
                customer_id="cust-impostor",
                rule_id="PROMO30",
                quote_id=q_owner.quote_row.id,
            )

        # Cross-ruleset quote_id remains rejected
        with pytest.raises(RuleValidationError, match="belongs to rule_set"):
            red_svc.reserve(
                rule_set_code=code_b,
                customer_id="cust-owner",
                rule_id="PROMO30",
                quote_id=q_owner.quote_row.id,
            )

        # Missing customer_id in stored quote JSON is rejected
        with pg_session_factory() as s_bad_q:
            # Verify trigger protects normal update; insert missing customer_context_json directly to test defense
            bad_q_id = uuid.uuid4()
            s_bad_q.execute(
                text(
                    """
                    INSERT INTO pricing_quotes (
                        id, rule_set_id, rule_set_version_id, rule_set_version_number, currency,
                        cart_input_json, customer_context_json, evaluated_at, engine_version,
                        engine_build_id, optimizer_config_json, is_search_space_complete,
                        termination_reason, original_total_minor, total_discount_minor,
                        final_total_minor, optimality_status, best_lower_bound_minor,
                        optimality_gap_minor, lines_json, pricing_trace_json, optimization_json
                    )
                    SELECT
                        :new_id, rule_set_id, rule_set_version_id, rule_set_version_number, currency,
                        cart_input_json, '{}'::jsonb, evaluated_at, engine_version,
                        engine_build_id, optimizer_config_json, is_search_space_complete,
                        termination_reason, original_total_minor, total_discount_minor,
                        final_total_minor, optimality_status, best_lower_bound_minor,
                        optimality_gap_minor, lines_json, pricing_trace_json, optimization_json
                    FROM pricing_quotes WHERE id = :src_id
                    """
                ),
                {"new_id": bad_q_id, "src_id": q_owner.quote_row.id},
            )
            s_bad_q.commit()
        with pytest.raises(CartValidationError, match="missing valid customer context"):
            red_svc.reserve(
                rule_set_code=code_a,
                customer_id="cust-owner",
                rule_id="PROMO30",
                quote_id=bad_q_id,
            )

        # Matching normalized customer ("  cust-owner  ") succeeds; blocks pricing until released, then re-enables
        hold = red_svc.reserve(
            rule_set_code=code_a,
            customer_id="  cust-owner  ",
            rule_id="PROMO30",
            quote_id=q_owner.quote_row.id,
        )
        assert hold.customer_id == "cust-owner"

        q_while_reserved = pricing_svc.price_cart(
            cart=_sample_cart("USD", 2000),
            customer_id="cust-owner",
            rule_set_code=code_a,
        )
        assert q_while_reserved.quote.final_total_minor == 2000

        red_svc.release(redemption_id=hold.id)
        q_after_release = pricing_svc.price_cart(
            cart=_sample_cart("USD", 2000),
            customer_id="cust-owner",
            rule_set_code=code_a,
        )
        assert q_after_release.quote.final_total_minor == 1600

        # QuoteService.get_quote detects non-conserving stored quote data & tampered snapshot hashes (real PG rows)
        with pg_session_factory() as s_tamper:
            q_corrupt_id = uuid.uuid4()
            s_tamper.execute(
                text(
                    """
                    INSERT INTO pricing_quotes (
                        id, rule_set_id, rule_set_version_id, rule_set_version_number, currency,
                        cart_input_json, customer_context_json, evaluated_at, engine_version,
                        engine_build_id, optimizer_config_json, is_search_space_complete,
                        termination_reason, original_total_minor, total_discount_minor,
                        final_total_minor, optimality_status, best_lower_bound_minor,
                        optimality_gap_minor, lines_json, pricing_trace_json, optimization_json
                    )
                    SELECT
                        :new_id, rule_set_id, rule_set_version_id, rule_set_version_number, currency,
                        cart_input_json, customer_context_json, evaluated_at, engine_version,
                        engine_build_id, optimizer_config_json, is_search_space_complete,
                        termination_reason, original_total_minor, total_discount_minor,
                        final_total_minor, optimality_status, best_lower_bound_minor,
                        optimality_gap_minor, '[]'::jsonb, pricing_trace_json, optimization_json
                    FROM pricing_quotes WHERE id = :src_id
                    """
                ),
                {"new_id": q_corrupt_id, "src_id": q_owner.quote_row.id},
            )

            # Insert an immutable version row with mismatched content_sha256 + quote referencing it
            bad_ver_id = uuid.uuid4()
            q_bad_hash_id = uuid.uuid4()
            s_tamper.execute(
                text(
                    """
                    INSERT INTO rule_set_versions (
                        id, rule_set_id, version_number, currency, rules_json, content_sha256, created_by
                    )
                    SELECT
                        :ver_id, rule_set_id, 99, currency, rules_json, :bad_sha, 'tamper-test'
                    FROM rule_set_versions WHERE id = :src_ver_id
                    """
                ),
                {
                    "ver_id": bad_ver_id,
                    "src_ver_id": q_owner.quote_row.rule_set_version_id,
                    "bad_sha": "0" * 64,
                },
            )
            s_tamper.execute(
                text(
                    """
                    INSERT INTO pricing_quotes (
                        id, rule_set_id, rule_set_version_id, rule_set_version_number, currency,
                        cart_input_json, customer_context_json, evaluated_at, engine_version,
                        engine_build_id, optimizer_config_json, is_search_space_complete,
                        termination_reason, original_total_minor, total_discount_minor,
                        final_total_minor, optimality_status, best_lower_bound_minor,
                        optimality_gap_minor, lines_json, pricing_trace_json, optimization_json
                    )
                    SELECT
                        :q_id, rule_set_id, :ver_id, 99, currency,
                        cart_input_json, customer_context_json, evaluated_at, engine_version,
                        engine_build_id, optimizer_config_json, is_search_space_complete,
                        termination_reason, original_total_minor, total_discount_minor,
                        final_total_minor, optimality_status, best_lower_bound_minor,
                        optimality_gap_minor, lines_json, pricing_trace_json, optimization_json
                    FROM pricing_quotes WHERE id = :src_id
                    """
                ),
                {"q_id": q_bad_hash_id, "ver_id": bad_ver_id, "src_id": q_owner.quote_row.id},
            )
            s_tamper.commit()

        with pytest.raises(SnapshotIntegrityError, match="failed financial/schema validation"):
            quote_svc.get_quote(q_corrupt_id)
        with pytest.raises(SnapshotIntegrityError, match="content_sha256 mismatch"):
            quote_svc.get_quote(q_bad_hash_id)
