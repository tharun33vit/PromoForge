"""End-to-end PostgreSQL 16 HTTP API integration tests for Phase 5C FastAPI routes."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import datetime, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.main import create_app


def _pg_test_settings(*, sweeper_enabled: bool = False) -> Settings:
    return Settings(
        app_name="PromoForgePGTest",
        app_env="test",
        sweeper_enabled=sweeper_enabled,
        sweeper_interval_seconds=60.0,
        rule_cache_refresh_interval_seconds=60.0,
        default_redemption_ttl_seconds=60,
        optimizer_search_budget=10_000,
    )


def _rule_fixed(
    rule_id: str,
    amount: int,
    *,
    stackable: bool = False,
    once_30d: bool = False,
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


def _make_client(pg_engine, pg_session_factory: sessionmaker[Session]) -> TestClient:
    app = create_app(
        settings_override=_pg_test_settings(sweeper_enabled=False),
        engine_override=pg_engine,
        session_factory_override=pg_session_factory,
    )
    return TestClient(app)


def test_api_rule_sets_pricing_replay_and_db_pool_release(
    pg_engine, pg_session_factory: sessionmaker[Session]
) -> None:
    code = f"api-rs-{uuid.uuid4()}"
    other_code = f"api-other-{uuid.uuid4()}"

    with _make_client(pg_engine, pg_session_factory) as client:
        # 1. Health reports ok database
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"
        assert h.json()["database"] == "ok"

        # 2. Create draft rule set & list with pagination
        c1 = client.post(
            "/api/v1/rule-sets",
            json={
                "code": code,
                "name": "API Rule Set",
                "currency": "USD",
                "draft_rules": [_rule_fixed("R1", 200)],
            },
        )
        assert c1.status_code == 201
        d1 = c1.json()
        assert d1["code"] == code
        assert d1["draft_revision"] == 1
        assert d1["active_version"] is None

        c_other = client.post(
            "/api/v1/rule-sets",
            json={"code": other_code, "name": "Other Set", "currency": "USD", "draft_rules": []},
        )
        assert c_other.status_code == 201

        listed = client.get("/api/v1/rule-sets?limit=2&offset=0")
        assert listed.status_code == 200
        assert listed.json()["total"] >= 2
        assert len(listed.json()["rule_sets"]) <= 2

        fetched = client.get(f"/api/v1/rule-sets/{code}")
        assert fetched.status_code == 200
        assert fetched.json()["id"] == d1["id"]

        # 3. Optimistic draft update & stale revision rejection (409)
        upd = client.put(
            f"/api/v1/rule-sets/{code}/draft",
            json={
                "expected_revision": 1,
                "name": "API Rule Set v1 Ready",
                "draft_rules": [
                    _rule_fixed("PROMO30", 500, once_30d=True),
                    _rule_fixed("STACK100", 100, stackable=True),
                    _rule_fixed("ALT250", 250, stackable=False),
                ],
            },
        )
        assert upd.status_code == 200
        assert upd.json()["draft_revision"] == 2

        stale = client.put(
            f"/api/v1/rule-sets/{code}/draft",
            json={"expected_revision": 1, "draft_rules": []},
        )
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "DRAFT_REVISION_CONFLICT"

        # 4. Publish v1 & verify invalid version publish rejection
        pub1 = client.post(
            f"/api/v1/rule-sets/{code}/publish",
            json={"published_by": "api-admin"},
        )
        assert pub1.status_code == 200
        p1 = pub1.json()
        assert p1["version_number"] == 1
        assert p1["published_by"] == "api-admin"

        bad_pub = client.post(
            f"/api/v1/rule-sets/{code}/publish",
            json={"published_by": "ops", "version_id": str(uuid.uuid4())},
        )
        assert bad_pub.status_code == 404
        assert bad_pub.json()["error"]["code"] == "NOT_FOUND"

        # 5. Pricing quote + real SQLAlchemy pool connection checkin check BEFORE optimization
        checked_out = 0
        lock = threading.Lock()
        conns_during_opt: list[int] = []

        def _on_checkout(_conn, _rec, _proxy) -> None:
            nonlocal checked_out
            with lock:
                checked_out += 1

        def _on_checkin(_conn, _rec) -> None:
            nonlocal checked_out
            with lock:
                checked_out -= 1

        event.listen(pg_engine, "checkout", _on_checkout)
        event.listen(pg_engine, "checkin", _on_checkin)
        try:
            from app.engine import optimizer as opt_mod

            real_opt = opt_mod.optimize_pricing

            def _spy_opt(*args, **kwargs):
                with lock:
                    conns_during_opt.append(checked_out)
                return real_opt(*args, **kwargs)

            eval_ts = "2026-08-10T12:00:00Z"
            with patch("app.services.pricing.optimize_pricing", side_effect=_spy_opt):
                q_resp = client.post(
                    "/api/v1/pricing/quote",
                    json={
                        "rule_set_code": code,
                        "cart": {
                            "currency": "USD",
                            "items": [
                                {
                                    "line_id": "L1",
                                    "sku": "shirt",
                                    "category": "apparel",
                                    "quantity": 1,
                                    "unit_price_minor": 2000,
                                }
                            ],
                        },
                        "customer": {"customer_id": "cust-api-1", "monthly_visit_count": 1},
                        "evaluated_at": eval_ts,
                    },
                )
        finally:
            event.remove(pg_engine, "checkout", _on_checkout)
            event.remove(pg_engine, "checkin", _on_checkin)

        assert conns_during_opt == [0]
        assert q_resp.status_code == 200
        q_body = q_resp.json()
        assert q_body["rule_set_version"] == 1
        assert q_body["final_total_minor"] == 1400  # PROMO30(500) + STACK100(100)
        assert datetime.fromisoformat(q_body["evaluated_at"].replace("Z", "+00:00")) == datetime(
            2026, 8, 10, 12, 0, tzinfo=timezone.utc
        )
        applied_ids = {a["rule"] for a in q_body["trace"]["applied"]}
        rejected_map = {r["rule"]: r["reason"] for r in q_body["trace"]["rejected"]}
        assert applied_ids == {"PROMO30", "STACK100"}
        assert rejected_map["ALT250"] == "worse_total"
        assert q_body["optimization"]["optimality_status"] == "OPTIMAL"

        quote_id = q_body["quote_id"]

        # Error cases on pricing
        bad_ccy = client.post(
            "/api/v1/pricing/quote",
            json={
                "rule_set_code": code,
                "cart": {
                    "currency": "EUR",
                    "items": [
                        {
                            "line_id": "L1",
                            "sku": "shirt",
                            "category": "apparel",
                            "quantity": 1,
                            "unit_price_minor": 1000,
                        }
                    ],
                },
                "customer": {"customer_id": "cust-api-1"},
            },
        )
        assert bad_ccy.status_code == 422
        assert bad_ccy.json()["error"]["code"] == "CURRENCY_MISMATCH"

        unknown_rs = client.post(
            "/api/v1/pricing/quote",
            json={
                "rule_set_code": f"missing-{uuid.uuid4()}",
                "cart": {
                    "currency": "USD",
                    "items": [
                        {
                            "line_id": "L1",
                            "sku": "shirt",
                            "category": "apparel",
                            "quantity": 1,
                            "unit_price_minor": 1000,
                        }
                    ],
                },
                "customer": {"customer_id": "cust-api-1"},
            },
        )
        assert unknown_rs.status_code == 404
        assert unknown_rs.json()["error"]["code"] == "NOT_FOUND"

        bad_cart = client.post(
            "/api/v1/pricing/quote",
            json={
                "rule_set_code": code,
                "cart": {
                    "currency": "USD",
                    "items": [
                        {
                            "line_id": "DUP",
                            "sku": "shirt",
                            "category": "apparel",
                            "quantity": 1,
                            "unit_price_minor": 1000,
                        },
                        {
                            "line_id": "DUP",
                            "sku": "cap",
                            "category": "accessories",
                            "quantity": 1,
                            "unit_price_minor": 500,
                        },
                    ],
                },
                "customer": {"customer_id": "cust-api-1"},
            },
        )
        assert bad_cart.status_code == 422
        assert bad_cart.json()["error"]["code"] == "INVALID_CART"

        # 6. Publish v2 changing all discounts -> verify version history, v1 immutability & quote replay stay pinned on v1!
        upd2 = client.put(
            f"/api/v1/rule-sets/{code}/draft",
            json={
                "expected_revision": 2,
                "draft_rules": [_rule_fixed("V2ONLY", 900)],
            },
        )
        assert upd2.status_code == 200
        pub2 = client.post(
            f"/api/v1/rule-sets/{code}/publish",
            json={"published_by": "api-admin-2"},
        )
        assert pub2.status_code == 200
        assert pub2.json()["version_number"] == 2

        hist = client.get(f"/api/v1/rule-sets/{code}/versions?limit=1&offset=0")
        assert hist.status_code == 200
        assert hist.json()["total"] == 2
        assert [v["version_number"] for v in hist.json()["versions"]] == [2]

        v1_detail = client.get(f"/api/v1/rule-sets/{code}/versions/1")
        assert v1_detail.status_code == 200
        assert v1_detail.json()["is_active"] is False
        assert {r["rule_id"] for r in v1_detail.json()["rules"]} == {"PROMO30", "STACK100", "ALT250"}

        v2_detail = client.get(f"/api/v1/rule-sets/{code}/versions/2")
        assert v2_detail.status_code == 200
        assert v2_detail.json()["is_active"] is True

        v_missing = client.get(f"/api/v1/rule-sets/{code}/versions/999")
        assert v_missing.status_code == 404

        # Quote GET & Replay MUST preserve historical v1 result despite active v2!
        persisted = client.get(f"/api/v1/pricing/quotes/{quote_id}")
        assert persisted.status_code == 200
        p_body = persisted.json()
        assert p_body["rule_set_version"] == 1
        assert p_body["quote"]["final_total_minor"] == 1400

        replayed = client.get(f"/api/v1/pricing/quotes/{quote_id}/replay")
        assert replayed.status_code == 200
        r_body = replayed.json()
        assert r_body["verification_status"] == "REPLAY_EXACT_MATCH"
        assert r_body["rule_set_version"] == 1
        assert r_body["quote"]["final_total_minor"] == 1400


def test_api_redemption_lifecycle_eligibility_expiry_and_customer_binding(
    pg_engine, pg_session_factory: sessionmaker[Session]
) -> None:
    code = f"api-red-{uuid.uuid4()}"

    with _make_client(pg_engine, pg_session_factory) as client:
        assert (
            client.post(
                "/api/v1/rule-sets",
                json={
                    "code": code,
                    "name": "Redemption API Set",
                    "currency": "USD",
                    "draft_rules": [
                        _rule_fixed("PROMO30", 500, once_30d=True),
                        _rule_fixed("ALWAYS", 100, stackable=True),
                    ],
                },
            ).status_code
            == 201
        )
        assert client.post(f"/api/v1/rule-sets/{code}/publish").status_code == 200

        # Quote for cust-owner
        q_res = client.post(
            "/api/v1/pricing/quote",
            json={
                "rule_set_code": code,
                "cart": {
                    "currency": "USD",
                    "items": [
                        {
                            "line_id": "L1",
                            "sku": "shirt",
                            "category": "apparel",
                            "quantity": 1,
                            "unit_price_minor": 2000,
                        }
                    ],
                },
                "customer": {"customer_id": "cust-owner"},
            },
        )
        assert q_res.status_code == 200
        quote_id = q_res.json()["quote_id"]
        assert q_res.json()["final_total_minor"] == 1400

        # Check eligibility before reservation
        el1 = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-owner&rule_id=PROMO30"
        )
        assert el1.status_code == 200
        assert el1.json()["eligible"] is True
        assert el1.json()["active_redeemed_rule_ids"] == []

        # Mismatched customer on quote_id rejected cleanly
        bad_bind = client.post(
            "/api/v1/redemptions/reserve",
            json={
                "rule_set_code": code,
                "customer_id": "cust-other",
                "rule_id": "PROMO30",
                "quote_id": quote_id,
            },
        )
        assert bad_bind.status_code == 422
        assert bad_bind.json()["error"]["code"] == "INVALID_CART"

        # Valid reservation with quote_id (no order_id accepted)
        res1 = client.post(
            "/api/v1/redemptions/reserve",
            json={
                "rule_set_code": code,
                "customer_id": "cust-owner",
                "rule_id": "PROMO30",
                "quote_id": quote_id,
                "ttl_seconds": 60,
            },
        )
        assert res1.status_code == 201
        hold1 = res1.json()
        assert hold1["status"] == "RESERVED"
        assert hold1["order_id"] is None
        assert hold1["quote_id"] == quote_id
        assert hold1["reserved_at"] is not None
        assert hold1["expires_at"] > hold1["reserved_at"]

        # Eligibility blocked and pricing excludes PROMO30 while RESERVED
        el2 = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-owner&rule_id=PROMO30"
        )
        assert el2.status_code == 200
        assert el2.json()["eligible"] is False
        assert el2.json()["active_redeemed_rule_ids"] == ["PROMO30"]

        q_blocked = client.post(
            "/api/v1/pricing/quote",
            json={
                "rule_set_code": code,
                "cart": {
                    "currency": "USD",
                    "items": [
                        {
                            "line_id": "L1",
                            "sku": "shirt",
                            "category": "apparel",
                            "quantity": 1,
                            "unit_price_minor": 2000,
                        }
                    ],
                },
                "customer": {"customer_id": "cust-owner"},
            },
        )
        assert q_blocked.status_code == 200
        assert q_blocked.json()["final_total_minor"] == 1900

        # Duplicate reservation fails 409 ALREADY_REDEEMED_30D
        dup = client.post(
            "/api/v1/redemptions/reserve",
            json={
                "rule_set_code": code,
                "customer_id": "cust-owner",
                "rule_id": "PROMO30",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["error"]["code"] == "ALREADY_REDEEMED_30D"

        # Release -> transitions cleanly -> re-release fails 409 -> eligibility restored
        rel = client.post(f"/api/v1/redemptions/{hold1['redemption_id']}/release")
        assert rel.status_code == 200
        assert rel.json()["status"] == "RELEASED"
        assert rel.json()["released_at"] is not None

        rel_again = client.post(f"/api/v1/redemptions/{hold1['redemption_id']}/release")
        assert rel_again.status_code == 409
        assert rel_again.json()["error"]["code"] == "INVALID_RESERVATION_STATE"

        # Reserve again & confirm cleanly
        res2 = client.post(
            "/api/v1/redemptions/reserve",
            json={"rule_set_code": code, "customer_id": "cust-owner", "rule_id": "PROMO30"},
        )
        assert res2.status_code == 201
        hold2_id = res2.json()["redemption_id"]

        conf = client.post(
            f"/api/v1/redemptions/{hold2_id}/confirm",
            json={"order_id": "ORD-API-CONF-1"},
        )
        assert conf.status_code == 200
        conf_body = conf.json()
        assert conf_body["status"] == "CONFIRMED"
        assert conf_body["order_id"] == "ORD-API-CONF-1"
        assert conf_body["confirmed_at"] is not None
        assert conf_body["effective_from"] == conf_body["confirmed_at"]

        conf_again = client.post(
            f"/api/v1/redemptions/{hold2_id}/confirm",
            json={"order_id": "ORD-API-CONF-2"},
        )
        assert conf_again.status_code == 409
        assert conf_again.json()["error"]["code"] == "INVALID_RESERVATION_STATE"

        fetched_red = client.get(f"/api/v1/redemptions/{hold2_id}")
        assert fetched_red.status_code == 200
        assert fetched_red.json()["order_id"] == "ORD-API-CONF-1"

        # Expired reservation returns 409 RESERVATION_EXPIRED on confirm & updates to EXPIRED
        res_exp = client.post(
            "/api/v1/redemptions/reserve",
            json={
                "rule_set_code": code,
                "customer_id": "cust-exp-api",
                "rule_id": "PROMO30",
                "ttl_seconds": 1,
            },
        )
        assert res_exp.status_code == 201
        exp_id = res_exp.json()["redemption_id"]
        time.sleep(1.25)

        exp_conf = client.post(
            f"/api/v1/redemptions/{exp_id}/confirm",
            json={"order_id": "ORD-TOO-LATE"},
        )
        assert exp_conf.status_code == 409
        assert exp_conf.json()["error"]["code"] == "RESERVATION_EXPIRED"

        exp_state = client.get(f"/api/v1/redemptions/{exp_id}")
        assert exp_state.status_code == 200
        assert exp_state.json()["status"] == "EXPIRED"
        assert exp_state.json()["order_id"] is None


def test_api_ready_endpoint_live_pg_and_unavailable_engine(
    pg_engine, pg_session_factory: sessionmaker[Session]
) -> None:
    with _make_client(pg_engine, pg_session_factory) as client:
        ready = client.get("/api/v1/ready")
        assert ready.status_code == 200
        body = ready.json()
        assert body["status"] == "ok"
        assert body["database"] == "ok"

    class _BrokenEngine:
        def connect(self):
            raise OperationalError(
                "SELECT 1",
                {},
                Exception("postgresql://promoforge:secretpg@db:5432/promoforge unreachable"),
            )

        def dispose(self) -> None:
            return None

    app_down = create_app(
        settings_override=Settings(
            app_name="PromoForgeTestPG",
            app_env="test",
            sweeper_enabled=False,
        ),
        engine_override=_BrokenEngine(),  # type: ignore[arg-type]
        session_factory_override=pg_session_factory,
    )
    with patch(
        "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
        side_effect=OperationalError("connect", {}, Exception("db unreachable")),
    ):
        with TestClient(app_down) as client:
            health = client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
            assert health.json()["database"] == "unavailable"

            ready_down = client.get("/api/v1/ready")
            assert ready_down.status_code == 503
            down_body = ready_down.json()
            assert down_body["status"] == "unavailable"
            assert down_body["database"] == "unavailable"
            assert "secretpg" not in ready_down.text
            assert "SELECT 1" not in ready_down.text


def test_api_redemption_eligibility_validates_rule_and_active_ruleset(
    pg_engine, pg_session_factory: sessionmaker[Session]
) -> None:
    code = f"api-elig-{uuid.uuid4()}"
    draft_only_code = f"api-elig-draft-{uuid.uuid4()}"

    with _make_client(pg_engine, pg_session_factory) as client:
        assert (
            client.post(
                "/api/v1/rule-sets",
                json={
                    "code": code,
                    "name": "Eligibility Validation Set",
                    "currency": "USD",
                    "draft_rules": [
                        _rule_fixed("PROMO30", 500, once_30d=True),
                        _rule_fixed("NON30D", 100, once_30d=False, stackable=True),
                    ],
                },
            ).status_code
            == 201
        )
        assert client.post(f"/api/v1/rule-sets/{code}/publish").status_code == 200

        # Draft-only ruleset (never published) -> 404 NOT_FOUND
        assert (
            client.post(
                "/api/v1/rule-sets",
                json={
                    "code": draft_only_code,
                    "name": "Draft Only Set",
                    "currency": "USD",
                    "draft_rules": [_rule_fixed("PROMO30", 500, once_30d=True)],
                },
            ).status_code
            == 201
        )

        # 1. Valid once_per_30_days rule -> 200 eligible=True
        ok = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-a&rule_id=PROMO30"
        )
        assert ok.status_code == 200
        assert ok.json()["eligible"] is True

        # 2. Unknown rule_id -> 404 NOT_FOUND
        unknown = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-a&rule_id=DOES_NOT_EXIST"
        )
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "NOT_FOUND"

        # 3. Incompatible rule (once_per_30_days=False) -> 422 INVALID_RULE_DEFINITION
        non30 = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-a&rule_id=NON30D"
        )
        assert non30.status_code == 422
        assert non30.json()["error"]["code"] == "INVALID_RULE_DEFINITION"

        # 4. Draft-only or nonexistent active ruleset -> 404 NOT_FOUND
        draft_elig = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={draft_only_code}&customer_id=cust-a&rule_id=PROMO30"
        )
        assert draft_elig.status_code == 404
        assert draft_elig.json()["error"]["code"] == "NOT_FOUND"

        missing_set = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code=missing-{uuid.uuid4()}&customer_id=cust-a&rule_id=PROMO30"
        )
        assert missing_set.status_code == 404
        assert missing_set.json()["error"]["code"] == "NOT_FOUND"

        # 5. Customer with RESERVED/CONFIRMED claim -> 200 eligible=False
        res = client.post(
            "/api/v1/redemptions/reserve",
            json={"rule_set_code": code, "customer_id": "cust-a", "rule_id": "PROMO30"},
        )
        assert res.status_code == 201
        hold_id = res.json()["redemption_id"]

        elig_reserved = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-a&rule_id=PROMO30"
        )
        assert elig_reserved.status_code == 200
        assert elig_reserved.json()["eligible"] is False
        assert "PROMO30" in elig_reserved.json()["active_redeemed_rule_ids"]

        assert (
            client.post(
                f"/api/v1/redemptions/{hold_id}/confirm",
                json={"order_id": "ORD-ELIG-1"},
            ).status_code
            == 200
        )
        elig_confirmed = client.get(
            f"/api/v1/redemptions/eligibility?rule_set_code={code}&customer_id=cust-a&rule_id=PROMO30"
        )
        assert elig_confirmed.status_code == 200
        assert elig_confirmed.json()["eligible"] is False

        # Whitespace rule_set_code in path -> 422 VALIDATION_ERROR
        ws = client.get("/api/v1/rule-sets/%20%20")
        assert ws.status_code == 422
        assert ws.json()["error"]["code"] == "VALIDATION_ERROR"
