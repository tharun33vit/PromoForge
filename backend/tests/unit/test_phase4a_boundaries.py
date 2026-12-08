"""Unit tests verifying Phase 4A pure-engine boundaries, hashing, and replay config classification."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from pathlib import Path

from app.core.exceptions import RuleValidationError
from app.db.repositories import (
    PersistedOptimizerConfig,
    canonical_rules_sha256,
    determine_termination_reason,
)
from app.domain.cart import Cart, CartItem, CustomerContext
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.optimizer import SearchBudget, optimize_pricing
from app.engine.rule_index import CompiledRuleIndex
from app.engine.version import ENGINE_VERSION, get_engine_build_id, get_engine_identity


def test_pure_engine_domain_and_financial_have_zero_db_or_http_imports() -> None:
    """Enforce modular-monolith invariant: pure pricing layers never import SQLAlchemy/FastAPI/DB."""
    app_root = Path(__file__).resolve().parents[2] / "app"
    forbidden = {"sqlalchemy", "psycopg2", "alembic", "fastapi", "starlette"}
    for layer in ("domain", "financial", "engine"):
        for py_path in sorted((app_root / layer).rglob("*.py")):
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        assert top not in forbidden, f"{py_path} imports {alias.name}"
                        assert not alias.name.startswith("app.db"), f"{py_path} imports {alias.name}"
                        assert not alias.name.startswith("app.api"), f"{py_path} imports {alias.name}"
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    assert top not in forbidden, f"{py_path} imports {node.module}"
                    assert not node.module.startswith("app.db"), f"{py_path} imports {node.module}"
                    assert not node.module.startswith("app.api"), f"{py_path} imports {node.module}"


def test_canonical_rules_sha256_is_deterministic_and_sensitive() -> None:
    rule_a = {
        "rule_id": "R1",
        "name": "Ten percent",
        "rule_type": "percentage",
        "target_scope": "item",
        "targets": ["SKU-1"],
        "percent_bps": 1000,
    }
    rule_b = {
        "targets": ["SKU-1"],
        "percent_bps": 1000,
        "target_scope": "item",
        "rule_type": "percentage",
        "name": "Ten percent",
        "rule_id": "R1",
    }
    h1 = canonical_rules_sha256(1, "USD", [rule_a])
    h2 = canonical_rules_sha256(1, "USD", [rule_b])
    assert len(h1) == 64
    assert h1 == h2
    assert h1 != canonical_rules_sha256(2, "USD", [rule_a])

    import pytest

    with pytest.raises(RuleValidationError):
        canonical_rules_sha256(1, "EUR", [rule_a])


def test_termination_reason_classification_and_engine_identity(monkeypatch) -> None:
    ident = get_engine_identity()
    assert ident.engine_version == ENGINE_VERSION
    assert len(ident.engine_build_id) == 64

    snap = parse_rule_set_snapshot(
        {
            "version": 1,
            "currency": "USD",
            "rules": [
                {
                    "rule_id": "F1",
                    "name": "Fix",
                    "rule_type": "fixed",
                    "target_scope": "item",
                    "targets": ["SKU-1"],
                    "amount_minor": 100,
                }
            ],
        }
    )
    idx = CompiledRuleIndex.from_snapshot(snap)
    cart = Cart(
        currency="USD",
        items=(CartItem(line_id="L1", sku="SKU-1", category="c", quantity=2, unit_price_minor=1000),),
    )
    cust = CustomerContext(customer_id="u1")
    now = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)

    res_ok = optimize_pricing(cart, idx, cust, now, budget=SearchBudget(max_nodes=1000))
    assert determine_termination_reason(res_ok, PersistedOptimizerConfig(max_nodes=1000)) == "NONE"

    res_cap = optimize_pricing(cart, idx, cust, now, max_total_candidates=1)
    assert (
        determine_termination_reason(
            res_cap, PersistedOptimizerConfig(max_nodes=1000, max_total_candidates=1)
        )
        == "CANDIDATE_CAP"
    )

    monkeypatch.setenv("PROMOFORGE_ENGINE_BUILD_ID", "custom-build-42")
    get_engine_build_id.cache_clear()
    try:
        assert get_engine_identity().engine_build_id == "custom-build-42"
    finally:
        get_engine_build_id.cache_clear()
