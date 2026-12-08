"""Focused unit tests for Phase 5A config, error handling, and HTTP API schemas."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import (
    DataError,
    DisconnectionError,
    IntegrityError,
    OperationalError,
    ProgrammingError,
    TimeoutError as SQLAlchemyTimeoutError,
)

from app.api.errors import ErrorResponse, register_exception_handlers
from app.api.schemas import (
    ActiveRuleSetVersionResponse,
    PersistedQuoteResponse,
    PricingQuoteRequest,
    PricingQuoteResponse,
    QuoteReplayResponse,
    RedemptionConfirmRequest,
    RedemptionReserveRequest,
    RedemptionResponse,
    RuleSetCreateRequest,
    RuleSetDetailResponse,
    RuleSetDraftUpdateRequest,
    RuleSetPublishResponse,
    RuleSetVersionHistoryResponse,
    RuleSetVersionSummaryResponse,
)
from app.core.config import Settings
from app.core.exceptions import (
    AllocationError,
    CartValidationError,
    ConflictError,
    CurrencyMismatchError,
    DraftRevisionConflictError,
    MoneyError,
    NotFoundError,
    PromoForgeError,
    RedemptionConflictError,
    RefundValidationError,
    ReplayVerificationError,
    ReservationExpiredError,
    ReservationStateError,
    RuleValidationError,
    SnapshotIntegrityError,
)
from app.db.models import (
    PricingQuoteModel,
    PromotionRedemptionModel,
    RuleSetActivationModel,
    RuleSetModel,
    RuleSetVersionModel,
)
from app.db.repositories import PersistedOptimizerConfig, ReplayVerificationResult
from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.pricing import OptimalityStatus
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.optimizer import SearchBudget, optimize_pricing
from app.engine.rule_index import CompiledRuleIndex


class _FakePgError(Exception):
    def __init__(self, msg: str, pgcode: str) -> None:
        super().__init__(msg)
        self.pgcode = pgcode


def test_settings_phase5a_defaults_env_coercion_and_validators(monkeypatch) -> None:
    s = Settings(_env_file=None)
    assert s.optimizer_search_budget == 10_000
    assert s.optimizer_max_time_ms is None
    assert s.rule_cache_refresh_interval_seconds == 2.0
    assert s.default_redemption_ttl_seconds == 900
    assert s.sweeper_enabled is True
    assert s.sweeper_interval_seconds == 60.0

    monkeypatch.setenv("SWEEPER_ENABLED", "false")
    monkeypatch.setenv("SWEEPER_INTERVAL_SECONDS", "12.5")
    monkeypatch.setenv("OPTIMIZER_MAX_TIME_MS", "45.0")
    monkeypatch.setenv("DEFAULT_REDEMPTION_TTL_SECONDS", "300")
    s_env = Settings(_env_file=None)
    assert s_env.sweeper_enabled is False
    assert s_env.sweeper_interval_seconds == 12.5
    assert s_env.optimizer_max_time_ms == 45.0
    assert s_env.default_redemption_ttl_seconds == 300

    for bad_kwargs in (
        {"sweeper_interval_seconds": 0.0},
        {"sweeper_interval_seconds": -1.0},
        {"sweeper_interval_seconds": float("nan")},
        {"sweeper_interval_seconds": float("inf")},
        {"optimizer_max_time_ms": 0.0},
        {"optimizer_max_time_ms": -5.0},
        {"optimizer_max_time_ms": float("inf")},
        {"default_redemption_ttl_seconds": 0},
        {"default_redemption_ttl_seconds": -10},
        {"optimizer_search_budget": 0},
    ):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, **bad_kwargs)


def _build_error_test_client() -> TestClient:
    test_app = FastAPI()
    register_exception_handlers(test_app)

    @test_app.post("/validate")
    def _validate(payload: PricingQuoteRequest) -> dict:
        return {"ok": True}

    @test_app.get("/raise/{kind}")
    def _raise_err(kind: str) -> None:
        mapping = {
            "currency": CurrencyMismatchError("USD != EUR"),
            "money": MoneyError("Negative minor amount"),
            "alloc": AllocationError("Exceeds total weight"),
            "refund": RefundValidationError("Already returned"),
            "cart": CartValidationError("Empty line"),
            "rule": RuleValidationError("Bad percentage"),
            "not_found": NotFoundError("RuleSet missing"),
            "draft": DraftRevisionConflictError("Expected rev 2"),
            "redeem_conflict": RedemptionConflictError("Already claimed"),
            "expired": ReservationExpiredError("409 ReservationExpired"),
            "state": ReservationStateError("Already confirmed"),
            "conflict": ConflictError("Generic conflict"),
            "snapshot": SnapshotIntegrityError("SECRET_HASH mismatch on row 42"),
            "replay": ReplayVerificationError("SECRET_DIVERGENCE on SQL"),
            "base": PromoForgeError("Domain base failure"),
            "pg_unique": IntegrityError("INSERT INTO secret", {}, _FakePgError("dup key", "23505")),
            "pg_excl": IntegrityError("INSERT INTO promo", {}, _FakePgError("excl", "23P01")),
            "pg_fk": IntegrityError("INSERT INTO q", {}, _FakePgError("fk", "23503")),
            "pg_check": IntegrityError("INSERT INTO q", {}, _FakePgError("chk", "23514")),
            "pg_data": DataError("SELECT 1", {}, Exception("numeric overflow")),
            "pg_op": OperationalError("postgresql://user:secret@host/db", {}, Exception("refused")),
            "pg_disc": DisconnectionError("lost connection"),
            "pg_to": SQLAlchemyTimeoutError("pool timeout"),
            "pg_prog": ProgrammingError("SELECT bad_col FROM secret_tbl", {}, Exception("col err")),
        }
        raise mapping[kind]

    return TestClient(test_app)


@pytest.mark.parametrize(
    ("kind", "expected_status", "expected_code", "forbidden_leak"),
    [
        ("currency", 422, "CURRENCY_MISMATCH", None),
        ("money", 422, "INVALID_MONETARY_VALUE", None),
        ("alloc", 422, "ALLOCATION_ERROR", None),
        ("refund", 422, "REFUND_VALIDATION_ERROR", None),
        ("cart", 422, "INVALID_CART", None),
        ("rule", 422, "INVALID_RULE_DEFINITION", None),
        ("not_found", 404, "NOT_FOUND", None),
        ("draft", 409, "DRAFT_REVISION_CONFLICT", None),
        ("redeem_conflict", 409, "ALREADY_REDEEMED_30D", None),
        ("expired", 409, "RESERVATION_EXPIRED", None),
        ("state", 409, "INVALID_RESERVATION_STATE", None),
        ("conflict", 409, "CONFLICT", None),
        ("snapshot", 500, "SNAPSHOT_INTEGRITY_ERROR", "SECRET_HASH"),
        ("replay", 500, "REPLAY_DIVERGENCE", "SECRET_DIVERGENCE"),
        ("base", 400, "DOMAIN_ERROR", None),
        ("pg_unique", 409, "DATABASE_CONFLICT", "secret"),
        ("pg_excl", 409, "DATABASE_CONFLICT", "INSERT"),
        ("pg_fk", 422, "DATABASE_CONSTRAINT_VIOLATION", "INSERT"),
        ("pg_check", 422, "DATABASE_CONSTRAINT_VIOLATION", "chk"),
        ("pg_data", 422, "INVALID_DATABASE_VALUE", "SELECT"),
        ("pg_op", 503, "DATABASE_UNAVAILABLE", "secret@host"),
        ("pg_disc", 503, "DATABASE_UNAVAILABLE", None),
        ("pg_to", 503, "DATABASE_UNAVAILABLE", None),
        ("pg_prog", 500, "INTERNAL_DATABASE_ERROR", "secret_tbl"),
    ],
)
def test_exception_handler_mappings_and_sanitization(
    kind: str,
    expected_status: int,
    expected_code: str,
    forbidden_leak: str | None,
) -> None:
    client = _build_error_test_client()
    resp = client.get(f"/raise/{kind}")
    assert resp.status_code == expected_status
    body = ErrorResponse.model_validate(resp.json())
    assert body.error.code == expected_code
    assert body.error.message
    if forbidden_leak is not None:
        assert forbidden_leak not in resp.text


def test_request_validation_error_format_sanitizes_input_and_rejects_floats() -> None:
    client = _build_error_test_client()
    resp = client.post(
        "/validate",
        json={
            "rule_set_code": "default",
            "cart": {
                "currency": "USD",
                "items": [
                    {
                        "line_id": "L1",
                        "sku": "SKU-SECRET-123",
                        "category": "cat",
                        "quantity": 1,
                        "unit_price_minor": 19.99,
                    }
                ],
            },
            "customer": {"customer_id": "CUST-SECRET-999"},
        },
    )
    assert resp.status_code == 422
    parsed = ErrorResponse.model_validate(resp.json())
    assert parsed.error.code == "VALIDATION_ERROR"
    assert isinstance(parsed.error.details, list)
    assert any("unit_price_minor" in item["loc"] for item in parsed.error.details)
    # Input values must not be echoed in details
    assert "SKU-SECRET-123" not in resp.text
    assert "CUST-SECRET-999" not in resp.text


def test_rule_set_schemas_validation_and_model_serialization() -> None:
    rule = {
        "rule_id": "R1",
        "name": "10% Shirt",
        "rule_type": "percentage",
        "target_scope": "item",
        "targets": ["shirt"],
        "percent_bps": 1000,
    }
    req = RuleSetCreateRequest.model_validate(
        {"code": " default ", "name": " Main ", "currency": "usd", "draft_rules": [rule]}
    )
    assert req.code == "default"
    assert req.name == "Main"
    assert req.currency == "USD"

    with pytest.raises(ValidationError):
        RuleSetCreateRequest.model_validate(
            {
                "code": "c",
                "name": "n",
                "currency": "USD",
                "draft_rules": [{**rule, "currency": "EUR"}],
            }
        )
    with pytest.raises(ValidationError):
        RuleSetDraftUpdateRequest.model_validate(
            {"expected_revision": 0, "draft_rules": [rule, rule]}
        )

    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    rs_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    rs_model = RuleSetModel(
        id=rs_id,
        code="default",
        name="Default",
        currency="USD",
        draft_rules_json=[rule],
        draft_revision=2,
        next_version_number=2,
        created_at=now,
        updated_at=now,
    )
    ver_model = RuleSetVersionModel(
        id=ver_id,
        rule_set_id=rs_id,
        version_number=1,
        currency="USD",
        rules_json=[rule],
        content_sha256="a" * 64,
        created_by="admin",
        created_at=now,
    )
    act_model = RuleSetActivationModel(
        rule_set_id=rs_id,
        active_version_id=ver_id,
        active_version_number=1,
        published_at=now,
        published_by="admin",
    )

    detail = RuleSetDetailResponse.from_models(rs_model, act_model)
    assert detail.active_version is not None
    assert detail.active_version.active_version_number == 1
    assert len(detail.draft_rules) == 1

    pub = RuleSetPublishResponse.from_models(
        rule_set_code="default", version=ver_model, activation=act_model
    )
    assert pub.version_number == 1

    hist = RuleSetVersionHistoryResponse(
        rule_set_id=rs_id,
        rule_set_code="default",
        total=1,
        limit=50,
        offset=0,
        versions=(RuleSetVersionSummaryResponse.from_model(ver_model),),
    )
    assert hist.total == 1

    active = ActiveRuleSetVersionResponse.from_models(
        rule_set_code="default", version=ver_model, activation=act_model
    )
    assert active.rules[0].rule_id == "R1"


def test_quote_and_replay_schemas_serialize_engine_and_db_models() -> None:
    snap = parse_rule_set_snapshot(
        {
            "version": 1,
            "currency": "USD",
            "rules": [
                {
                    "rule_id": "R1",
                    "name": "Fix 300",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["shirt"],
                    "amount_minor": 300,
                }
            ],
        }
    )
    idx = CompiledRuleIndex.from_snapshot(snap)
    cart = Cart(
        currency="USD",
        items=(CartItem(line_id="L1", sku="shirt", category="apparel", quantity=2, unit_price_minor=1500),),
    )
    cust = CustomerContext(customer_id="c1")
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    opt_res = optimize_pricing(cart, idx, cust, now, budget=SearchBudget(max_nodes=1000))

    q_id = uuid.uuid4()
    rs_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    q_row = PricingQuoteModel(
        id=q_id,
        rule_set_id=rs_id,
        rule_set_version_id=ver_id,
        rule_set_version_number=1,
        currency="USD",
        cart_input_json=cart.model_dump(mode="json"),
        customer_context_json={
            "customer_id": "c1",
            "branch_id": None,
            "monthly_visit_count": 1,
            "redeemed_rule_ids_30d": [],
        },
        evaluated_at=now,
        engine_version="0.3.0",
        engine_build_id="b" * 64,
        optimizer_config_json=PersistedOptimizerConfig(max_nodes=1000).model_dump(mode="json"),
        is_search_space_complete=True,
        termination_reason="NONE",
        original_total_minor=opt_res.quote.original_total_minor,
        total_discount_minor=opt_res.quote.total_discount_minor,
        final_total_minor=opt_res.quote.final_total_minor,
        optimality_status=OptimalityStatus.OPTIMAL.value,
        best_lower_bound_minor=opt_res.quote.final_total_minor,
        optimality_gap_minor=0,
        lines_json=[line.model_dump(mode="json") for line in opt_res.quote.lines],
        pricing_trace_json=opt_res.quote.trace.model_dump(mode="json"),
        optimization_json=opt_res.quote.optimization.model_dump(mode="json")
        if opt_res.quote.optimization
        else None,
        created_at=now,
    )

    resp = PricingQuoteResponse.from_domain_and_model(
        quote_row=q_row, rule_set_code="default", quote=opt_res.quote
    )
    assert resp.final_total_minor == 2400
    assert resp.termination_reason == "NONE"

    persisted = PersistedQuoteResponse.from_model(q_row)
    assert persisted.quote.final_total_minor == 2400

    replay = QuoteReplayResponse.from_replay_result(
        ReplayVerificationResult(
            quote_id=q_id,
            verification_status="REPLAY_EXACT_MATCH",
            quote=opt_res.quote,
            rule_set_id=rs_id,
            rule_set_version_id=ver_id,
            rule_set_version_number=1,
            termination_reason="NONE",
            stored_engine_version="0.3.0",
            stored_engine_build_id="b" * 64,
            recomputed_quote=opt_res.quote,
        )
    )
    assert replay.verification_status == "REPLAY_EXACT_MATCH"
    assert replay.recomputed_quote is not None

    with pytest.raises(ValidationError):
        PricingQuoteResponse.model_validate(
            {**resp.model_dump(mode="json"), "final_total_minor": 2400.5}
        )


def test_redemption_schemas_enforce_no_initial_order_id_and_serialize_models() -> None:
    req = RedemptionReserveRequest.model_validate(
        {"customer_id": " c1 ", "rule_id": " PROMO30 ", "ttl_seconds": 300}
    )
    assert req.customer_id == "c1"
    assert req.rule_id == "PROMO30"

    # Rejects order_id on initial reservation (extra='forbid')
    with pytest.raises(ValidationError):
        RedemptionReserveRequest.model_validate(
            {"customer_id": "c1", "rule_id": "PROMO30", "order_id": "ORD-EARLY"}
        )

    with pytest.raises(ValidationError):
        RedemptionConfirmRequest.model_validate({"order_id": "   "})

    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)
    row = PromotionRedemptionModel(
        id=uuid.uuid4(),
        rule_set_id=uuid.uuid4(),
        rule_set_version_id=uuid.uuid4(),
        quote_id=None,
        customer_id="c1",
        rule_id="PROMO30",
        branch_id="b1",
        order_id=None,
        status="RESERVED",
        ttl_seconds=900,
        window_days=30,
        reserved_at=now,
        expires_at=now + timedelta(seconds=900),
        effective_from=now,
        active_until=now + timedelta(seconds=900),
        confirmed_at=None,
        released_at=None,
    )
    serialized = RedemptionResponse.from_model(row)
    assert serialized.status == "RESERVED"
    assert serialized.order_id is None
