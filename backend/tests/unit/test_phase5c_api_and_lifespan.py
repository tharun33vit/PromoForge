"""Unit tests for Phase 5C OpenAPI docs, health failure handling, lifespan, and error sanitization."""

from __future__ import annotations

import asyncio
import uuid
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.core.exceptions import RuleValidationError
from app.db.repositories.rule_sets import RuleSetRepository
from app.main import create_app
from app.services.snapshot_cache import CacheRefreshResult


def _unit_settings(*, sweeper_enabled: bool = False, interval: float = 60.0) -> Settings:
    return Settings(
        app_name="PromoForgeTest",
        app_env="test",
        sweeper_enabled=sweeper_enabled,
        sweeper_interval_seconds=interval,
        rule_cache_refresh_interval_seconds=10.0,
    )


class _DummyConnEngine:
    def __init__(self, *, fail: bool = False) -> None:
        self._fail = fail

    @contextmanager
    def connect(self):
        if self._fail:
            raise OperationalError(
                "SELECT 1",
                {},
                Exception("FATAL: password failed for postgresql://promoforge:secret@10.0.0.5:5432/db"),
            )
        yield _DummyConn()

    def dispose(self) -> None:
        return None


class _DummyConn:
    def execute(self, *_args, **_kwargs):
        return 1


def test_openapi_schema_and_docs_available() -> None:
    app = create_app(
        settings_override=_unit_settings(sweeper_enabled=False),
        engine_override=_DummyConnEngine(fail=False),  # type: ignore[arg-type]
    )
    client = TestClient(app)

    docs_resp = client.get("/docs")
    assert docs_resp.status_code == 200

    openapi_resp = client.get("/openapi.json")
    assert openapi_resp.status_code == 200
    spec = openapi_resp.json()
    paths = spec["paths"]

    expected_paths = {
        "/api/v1/health",
        "/api/v1/rule-sets",
        "/api/v1/rule-sets/{rule_set_code}",
        "/api/v1/rule-sets/{rule_set_code}/draft",
        "/api/v1/rule-sets/{rule_set_code}/publish",
        "/api/v1/rule-sets/{rule_set_code}/versions",
        "/api/v1/rule-sets/{rule_set_code}/versions/{version_number}",
        "/api/v1/pricing/quote",
        "/api/v1/pricing/quotes/{quote_id}",
        "/api/v1/pricing/quotes/{quote_id}/replay",
        "/api/v1/redemptions/reserve",
        "/api/v1/redemptions/{redemption_id}/confirm",
        "/api/v1/redemptions/{redemption_id}/release",
        "/api/v1/redemptions/eligibility",
        "/api/v1/redemptions/{redemption_id}",
    }
    assert expected_paths.issubset(set(paths.keys()))
    assert "ErrorResponse" in spec["components"]["schemas"]
    assert "PricingQuoteResponse" in spec["components"]["schemas"]


def test_health_database_unavailable_does_not_leak_secrets() -> None:
    app = create_app(
        settings_override=_unit_settings(sweeper_enabled=False),
        engine_override=_DummyConnEngine(fail=True),  # type: ignore[arg-type]
    )
    client = TestClient(app)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "unavailable"
    assert body["sweeper_enabled"] is False
    assert body["sweeper_running"] is False
    text_body = resp.text
    assert "secret" not in text_body
    assert "10.0.0.5" not in text_body


def test_lifespan_cache_warmup_degraded_startup_and_sweeper_lifecycle() -> None:
    dummy_engine = _DummyConnEngine(fail=False)

    # 1. Warm startup + sweeper disabled
    with patch(
        "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
        return_value=CacheRefreshResult(
            refreshed_rule_set_ids=(uuid.uuid4(),), failed_rule_sets={}
        ),
    ):
        app_no_sweep = create_app(
            settings_override=_unit_settings(sweeper_enabled=False),
            engine_override=dummy_engine,  # type: ignore[arg-type]
        )
        with TestClient(app_no_sweep) as client:
            assert app_no_sweep.state.startup_cache_warmed is True
            assert app_no_sweep.state.sweeper is None
            r = client.get("/api/v1/health")
            assert r.status_code == 200
            assert r.json()["sweeper_running"] is False

    # 2. Degraded startup if cache warm-up fails + sweeper enabled + graceful shutdown (no dangling task)
    sweeper_ticks = 0

    def _fake_sweep(self_sweeper) -> int:
        nonlocal sweeper_ticks
        sweeper_ticks += 1
        return 0

    with (
        patch(
            "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
            side_effect=OperationalError("connect", {}, Exception("db unreachable")),
        ),
        patch("app.db.sweeper.ReservationExpirationSweeper.sweep_once", side_effect=_fake_sweep, autospec=True),
    ):
        app_sweep = create_app(
            settings_override=_unit_settings(sweeper_enabled=True, interval=0.05),
            engine_override=dummy_engine,  # type: ignore[arg-type]
        )
        sweeper_task = None
        with TestClient(app_sweep) as client:
            assert app_sweep.state.startup_cache_warmed is False
            assert app_sweep.state.sweeper is not None
            sweeper_task = app_sweep.state.sweeper._task
            assert sweeper_task is not None and not sweeper_task.done()

            r = client.get("/api/v1/health")
            assert r.status_code == 200
            assert r.json()["sweeper_enabled"] is True
            assert r.json()["sweeper_running"] is True

        assert app_sweep.state.sweeper is None
        assert sweeper_task is not None and sweeper_task.done()
        assert sweeper_ticks >= 1


def test_api_error_envelope_for_validation_and_sanitized_db_failure() -> None:
    app = create_app(
        settings_override=_unit_settings(sweeper_enabled=False),
        engine_override=_DummyConnEngine(fail=True),  # type: ignore[arg-type]
    )
    with patch(
        "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
        return_value=CacheRefreshResult(refreshed_rule_set_ids=(), failed_rule_sets={}),
    ):
        with TestClient(app) as client:
            # Extra order_id rejected cleanly with sanitized ErrorResponse
            bad_res = client.post(
                "/api/v1/redemptions/reserve",
                json={"customer_id": "c1", "rule_id": "PROMO30", "order_id": "ORD-EARLY"},
            )
            assert bad_res.status_code == 422
            err_body = bad_res.json()
            assert err_body["error"]["code"] == "VALIDATION_ERROR"
            assert "ORD-EARLY" not in bad_res.text

            # Negative version_number rejected cleanly with 422
            bad_ver = client.get("/api/v1/rule-sets/default/versions/0")
            assert bad_ver.status_code == 422
            assert bad_ver.json()["error"]["code"] == "VALIDATION_ERROR"

            # Simulated SQLAlchemy OperationalError returns 503 with zero DSN/credential leaks
            def _raise_db_err(*_args, **_kwargs):
                raise OperationalError(
                    "SELECT * FROM pricing_quotes",
                    {},
                    Exception("postgresql://promoforge:supersecret@db:5432/promoforge down"),
                )

            with patch.object(
                app.state.quote_service, "get_quote", side_effect=_raise_db_err
            ):
                db_err = client.get(f"/api/v1/pricing/quotes/{uuid.uuid4()}")
            assert db_err.status_code == 503
            db_payload = db_err.json()
            assert db_payload["error"]["code"] == "DATABASE_UNAVAILABLE"
            assert "supersecret" not in db_err.text
            assert "SELECT * FROM" not in db_err.text


def test_ready_endpoint_returns_200_and_sanitized_503_and_openapi() -> None:
    app_ok = create_app(
        settings_override=_unit_settings(sweeper_enabled=False),
        engine_override=_DummyConnEngine(fail=False),  # type: ignore[arg-type]
    )
    with patch(
        "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
        return_value=CacheRefreshResult(refreshed_rule_set_ids=(), failed_rule_sets={}),
    ):
        with TestClient(app_ok) as client:
            ready = client.get("/api/v1/ready")
            assert ready.status_code == 200
            body = ready.json()
            assert body["status"] == "ok"
            assert body["database"] == "ok"
            assert body["service"] == "PromoForgeTest"

            health = client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            schema = client.get("/openapi.json")
            assert schema.status_code == 200
            assert "/api/v1/ready" in schema.json()["paths"]

    app_down = create_app(
        settings_override=_unit_settings(sweeper_enabled=False),
        engine_override=_DummyConnEngine(fail=True),  # type: ignore[arg-type]
    )
    with patch(
        "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
        side_effect=OperationalError("connect", {}, Exception("db down")),
    ):
        with TestClient(app_down) as client:
            health_down = client.get("/api/v1/health")
            assert health_down.status_code == 200
            assert health_down.json()["status"] == "ok"
            assert health_down.json()["database"] == "unavailable"

            ready_down = client.get("/api/v1/ready")
            assert ready_down.status_code == 503
            down_body = ready_down.json()
            assert down_body["status"] == "unavailable"
            assert down_body["database"] == "unavailable"
            assert down_body["sweeper_enabled"] is False
            assert down_body["sweeper_running"] is False
            assert "secret" not in ready_down.text
            assert "10.0.0.5" not in ready_down.text
            assert "SELECT 1" not in ready_down.text


def test_lifespan_disposes_app_owned_engine_when_sweeper_start_fails() -> None:
    mock_engine = MagicMock(spec=Engine)
    mock_engine.dispose = MagicMock()

    with (
        patch("app.main.create_engine", return_value=mock_engine),
        patch("app.main.sessionmaker", return_value=MagicMock()),
        patch(
            "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
            return_value=CacheRefreshResult(refreshed_rule_set_ids=(), failed_rule_sets={}),
        ),
        patch(
            "app.db.sweeper.ReservationExpirationSweeper.start",
            side_effect=RuntimeError("sweeper boom"),
        ),
        patch("app.db.sweeper.ReservationExpirationSweeper.stop") as mock_stop,
    ):
        app = create_app(settings_override=_unit_settings(sweeper_enabled=True))
        with pytest.raises(RuntimeError, match="sweeper boom"):
            with TestClient(app):
                pass

    mock_stop.assert_not_called()
    mock_engine.dispose.assert_called_once()


def test_lifespan_stops_sweeper_and_disposes_app_owned_engine_once_on_shutdown() -> None:
    mock_engine = MagicMock(spec=Engine)
    mock_engine.dispose = MagicMock()

    with (
        patch("app.main.create_engine", return_value=mock_engine),
        patch("app.main.sessionmaker", return_value=MagicMock()),
        patch(
            "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
            return_value=CacheRefreshResult(refreshed_rule_set_ids=(), failed_rule_sets={}),
        ),
        patch("app.db.sweeper.ReservationExpirationSweeper.sweep_once", return_value=0),
    ):
        app = create_app(
            settings_override=_unit_settings(sweeper_enabled=True, interval=0.05)
        )
        sweeper_task = None
        with TestClient(app):
            assert app.state.sweeper is not None
            sweeper_task = app.state.sweeper._task
            assert sweeper_task is not None and not sweeper_task.done()

    assert app.state.sweeper is None
    assert sweeper_task is not None and sweeper_task.done()
    mock_engine.dispose.assert_called_once()


def test_whitespace_rule_set_code_path_and_repository_rejected_cleanly() -> None:
    repo = RuleSetRepository()
    mock_session = MagicMock()
    with pytest.raises(RuleValidationError, match="non-empty string"):
        repo.get_by_code(mock_session, "   ")
    with pytest.raises(RuleValidationError, match="non-empty string"):
        repo.get_active_version_by_code(mock_session, code="\t ")

    app = create_app(
        settings_override=_unit_settings(sweeper_enabled=False),
        engine_override=_DummyConnEngine(fail=False),  # type: ignore[arg-type]
    )
    with patch(
        "app.services.snapshot_cache.RuleSetSnapshotCache.refresh_all",
        return_value=CacheRefreshResult(refreshed_rule_set_ids=(), failed_rule_sets={}),
    ):
        with TestClient(app) as client:
            for method, url, kwargs in (
                ("GET", "/api/v1/rule-sets/%20%20", {}),
                ("PUT", "/api/v1/rule-sets/%20%20/draft", {"json": {"rules": []}}),
                ("POST", "/api/v1/rule-sets/%20%20/publish", {"json": {}}),
                ("GET", "/api/v1/rule-sets/%20%20/versions", {}),
                ("GET", "/api/v1/rule-sets/%20%20/versions/1", {}),
            ):
                resp = client.request(method, url, **kwargs)
                assert resp.status_code == 422, f"{method} {url} -> {resp.status_code}"
                assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
