"""Unit and concurrency tests for CompiledRuleSetSnapshot, RuleSetSnapshotCache, and services."""

from __future__ import annotations

import ast
import inspect
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import FrozenInstanceError
import math
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import OperationalError

from app.core.exceptions import (
    CartValidationError,
    CurrencyMismatchError,
    NotFoundError,
    RuleValidationError,
    SnapshotIntegrityError,
)
from app.db.models import RuleSetActivationModel, RuleSetModel, RuleSetVersionModel
from app.db.repositories.quotes import PersistedOptimizerConfig
from app.db.repositories.redemptions import RedemptionRepository
from app.db.repositories.rule_sets import RuleSetRepository, canonical_rules_sha256
from app.domain.cart import Cart, CartItem
from app.engine.version import get_engine_identity
from app.services import (
    CompiledRuleSetSnapshot,
    PricingService,
    RedemptionService,
    RuleSetSnapshotCache,
)

NOW = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)


def _sample_rule(rule_id: str = "R1", amount: int = 200, *, once_30d: bool = False) -> dict:
    return {
        "rule_id": rule_id,
        "name": f"Rule {rule_id}",
        "rule_type": "fixed",
        "target_scope": "item",
        "targets": ["shirt"],
        "amount_minor": amount,
        "customer_eligibility": {"once_per_30_days": once_30d},
    }


def _make_orm_bundle(
    *,
    rs_id: uuid.UUID | None = None,
    code: str = "default",
    version_number: int = 1,
    currency: str = "USD",
    rules_json: object | None = None,
    tamper_hash: bool = False,
) -> tuple[RuleSetModel, RuleSetVersionModel, RuleSetActivationModel]:
    rid = rs_id or uuid.uuid4()
    vid = uuid.uuid4()
    raw_rules = [_sample_rule("R1", 200)] if rules_json is None else rules_json
    sha = (
        "0" * 64
        if tamper_hash
        else canonical_rules_sha256(
            version_number,
            currency,
            raw_rules if isinstance(raw_rules, list) else [],
        )
    )
    rs = RuleSetModel(
        id=rid,
        code=code,
        name="Test Rule Set",
        currency=currency,
        draft_rules_json=[],
        draft_revision=1,
        next_version_number=version_number + 1,
        created_at=NOW,
        updated_at=NOW,
    )
    ver = RuleSetVersionModel(
        id=vid,
        rule_set_id=rid,
        version_number=version_number,
        currency=currency,
        rules_json=raw_rules,  # type: ignore[arg-type]
        content_sha256=sha,
        created_by="tester",
        created_at=NOW,
    )
    act = RuleSetActivationModel(
        rule_set_id=rid,
        active_version_id=vid,
        active_version_number=version_number,
        published_at=NOW,
        published_by="tester",
    )
    return rs, ver, act


class _DummySession:
    def __init__(self, tracker: list[str] | None = None, name: str = "session") -> None:
        self.tracker = tracker
        self.name = name
        self.closed = False
        self.committed = False
        self.rolled_back = False

    def close(self) -> None:
        self.closed = True
        if self.tracker is not None:
            self.tracker.append(f"{self.name}:close")

    def commit(self) -> None:
        self.committed = True
        if self.tracker is not None:
            self.tracker.append(f"{self.name}:commit")

    def rollback(self) -> None:
        self.rolled_back = True
        if self.tracker is not None:
            self.tracker.append(f"{self.name}:rollback")


class TestCompiledRuleSetSnapshot:
    def test_valid_snapshot_conversion_and_immutability(self) -> None:
        rs, ver, act = _make_orm_bundle(version_number=3, rules_json=[_sample_rule("PROMO", 300, once_30d=True)])
        snap = CompiledRuleSetSnapshot.from_models(rule_set=rs, version=ver, activation=act)

        assert snap.rule_set_id == rs.id
        assert snap.rule_set_code == "default"
        assert snap.version_id == ver.id
        assert snap.version_number == 3
        assert snap.currency == "USD"
        assert snap.has_once_per_30_days is True
        assert snap.engine_version == get_engine_identity().engine_version
        assert snap.engine_build_id == get_engine_identity().engine_build_id
        assert len(snap.rules) == 1
        assert snap.rules[0].rule_id == "PROMO"

        # Verify immutability of both snapshot dataclass and nested PromotionRule models.
        with pytest.raises(FrozenInstanceError):
            snap.version_number = 999  # type: ignore[misc]
        with pytest.raises(Exception):
            snap.rules[0].amount_minor = 999  # type: ignore[misc]

        # Mutating source ORM model afterward must NOT alter the immutable runtime snapshot.
        ver.rules_json.append(_sample_rule("INJECTED", 999))
        assert [r.rule_id for r in snap.rules] == ["PROMO"]

    def test_malformed_json_tampered_hash_lineage_and_engine_version_rejected(self) -> None:
        rs, ver_bad, act = _make_orm_bundle()
        ver_bad.rules_json = [{"rule_id": "BAD", "rule_type": "nonexistent_type"}]
        with pytest.raises(RuleValidationError):
            CompiledRuleSetSnapshot.from_models(rule_set=rs, version=ver_bad, activation=act)

        rs2, ver_tampered, act2 = _make_orm_bundle(tamper_hash=True)
        with pytest.raises(SnapshotIntegrityError, match="content_sha256"):
            CompiledRuleSetSnapshot.from_models(
                rule_set=rs2, version=ver_tampered, activation=act2
            )

        rs3, ver3, act3 = _make_orm_bundle()
        act3.active_version_number = 999
        with pytest.raises(SnapshotIntegrityError, match="lineage mismatch"):
            CompiledRuleSetSnapshot.from_models(rule_set=rs3, version=ver3, activation=act3)

        rs4, ver4, act4 = _make_orm_bundle()
        with pytest.raises(SnapshotIntegrityError, match="Incompatible engine version"):
            CompiledRuleSetSnapshot.from_models(
                rule_set=rs4,
                version=ver4,
                activation=act4,
                expected_engine_version="99.9.9",
            )


class _StubRepo:
    def __init__(self) -> None:
        self.by_code: dict[str, object] = {}
        self.by_id: dict[uuid.UUID, object] = {}
        self.load_hook = None

    def set_bundle(self, rs: RuleSetModel, ver: RuleSetVersionModel, act: RuleSetActivationModel) -> None:
        self.by_code[rs.code] = (rs, ver, act)
        self.by_id[rs.id] = (rs, ver, act)

    def _resolve(self, item: object):
        if callable(self.load_hook):
            self.load_hook()
        if isinstance(item, Exception):
            raise item
        rs, ver, act = item  # type: ignore[misc]
        from app.domain.promotions import parse_rule_set_snapshot

        snap = parse_rule_set_snapshot(
            {
                "version": ver.version_number,
                "currency": ver.currency,
                "rules": list(ver.rules_json),
            }
        )
        return rs, ver, act, snap

    def get_active_version_by_code(self, session, *, code="default", verify_hash=True):
        if code not in self.by_code:
            raise NotFoundError(f"missing code={code}")
        return self._resolve(self.by_code[code])

    def get_active_version_by_id(self, session, *, rule_set_id, verify_hash=True):
        if rule_set_id not in self.by_id:
            raise NotFoundError(f"missing id={rule_set_id}")
        return self._resolve(self.by_id[rule_set_id])

    def list_active_rule_set_ids(self, session):
        return list(self.by_id.keys())


class TestRuleSetSnapshotCache:
    def test_atomic_swap_pinned_snapshot_and_failed_refresh_retains_previous(self) -> None:
        now_box = [0.0]
        repo = _StubRepo()
        rs_id = uuid.uuid4()
        rs1, ver1, act1 = _make_orm_bundle(rs_id=rs_id, version_number=1, rules_json=[_sample_rule("R1", 200)])
        repo.set_bundle(rs1, ver1, act1)

        sessions: list[_DummySession] = []

        def _sf():
            s = _DummySession()
            sessions.append(s)
            return s

        cache = RuleSetSnapshotCache(
            _sf,  # type: ignore[arg-type]
            repo=repo,  # type: ignore[arg-type]
            refresh_interval_seconds=2.0,
            clock=lambda: now_box[0],
        )

        # Cache miss on unknown code raises NotFoundError and never caches empty snapshot
        with pytest.raises(NotFoundError):
            cache.get_by_code("missing")
        assert cache.peek_by_code("missing") is None

        # Initial load pins v1
        pinned_v1 = cache.get_by_code("default")
        assert pinned_v1.version_number == 1
        assert all(s.closed for s in sessions)

        # Publish v2 in repo, advance TTL, verify previous pinned reference stays v1 while new call sees v2
        rs2, ver2, act2 = _make_orm_bundle(rs_id=rs_id, version_number=2, rules_json=[_sample_rule("R2", 500)])
        repo.set_bundle(rs2, ver2, act2)
        assert cache.get_by_code("default").version_number == 1  # still within 2.0s TTL

        now_box[0] = 3.0
        snap_v2 = cache.get_by_code("default")
        assert snap_v2.version_number == 2
        assert pinned_v1.version_number == 1
        assert [r.rule_id for r in pinned_v1.rules] == ["R1"]
        assert [r.rule_id for r in snap_v2.rules] == ["R2"]

        # Corrupt repo for v3: explicit refresh raises AND cache continues serving intact v2
        rs3, ver3, act3 = _make_orm_bundle(rs_id=rs_id, version_number=3, tamper_hash=True)
        repo.by_code["default"] = (rs3, ver3, act3)
        repo.by_id[rs_id] = (rs3, ver3, act3)

        now_box[0] = 6.0
        # Automatic TTL refresh retains prior valid snapshot v2 without failing callers
        fallback = cache.get_by_id(rs_id)
        assert fallback.version_number == 2
        # Explicit refresh raises integrity error but leaves v2 intact
        with pytest.raises(SnapshotIntegrityError):
            cache.refresh_by_id(rs_id)
        assert cache.peek_by_id(rs_id) is fallback

    def test_concurrent_readers_during_refresh_never_observe_partial_or_mixed_versions(self) -> None:
        now_box = [0.0]
        repo = _StubRepo()
        rs_id = uuid.uuid4()
        rs1, ver1, act1 = _make_orm_bundle(
            rs_id=rs_id, version_number=1, rules_json=[_sample_rule("V1_A", 100), _sample_rule("V1_B", 150)]
        )
        repo.set_bundle(rs1, ver1, act1)

        cache = RuleSetSnapshotCache(
            lambda: _DummySession(),  # type: ignore[arg-type]
            repo=repo,  # type: ignore[arg-type]
            refresh_interval_seconds=10.0,
            clock=lambda: now_box[0],
        )
        assert cache.get_by_id(rs_id).version_number == 1

        # Prepare v2 with a synchronization barrier during repo load
        rs2, ver2, act2 = _make_orm_bundle(
            rs_id=rs_id, version_number=2, rules_json=[_sample_rule("V2_A", 250), _sample_rule("V2_B", 350)]
        )
        repo.set_bundle(rs2, ver2, act2)
        entered_load = threading.Event()
        release_load = threading.Event()

        def _slow_hook() -> None:
            entered_load.set()
            assert release_load.wait(timeout=5.0)

        repo.load_hook = _slow_hook

        observed: list[tuple[int, tuple[str, ...]]] = []
        reader_errors: list[BaseException] = []

        def _refresh_worker() -> None:
            cache.refresh_by_id(rs_id)

        def _reader_worker() -> None:
            try:
                for _ in range(150):
                    s = cache.get_by_id(rs_id)
                    observed.append((s.version_number, tuple(r.rule_id for r in s.rules)))
            except BaseException as exc:
                reader_errors.append(exc)

        with ThreadPoolExecutor(max_workers=6) as pool:
            ref_fut = pool.submit(_refresh_worker)
            assert entered_load.wait(timeout=5.0)
            read_futs = [pool.submit(_reader_worker) for _ in range(5)]
            # Let readers hit cache while refresh is blocked in DB I/O
            threading.Event().wait(0.02)
            release_load.set()
            ref_fut.result(timeout=5.0)
            for f in read_futs:
                f.result(timeout=5.0)

        assert not reader_errors
        assert observed
        # Every single observation must strictly match complete v1 OR complete v2, never mixed
        for ver_num, rule_ids in observed:
            if ver_num == 1:
                assert rule_ids == ("V1_A", "V1_B")
            else:
                assert ver_num == 2
                assert rule_ids == ("V2_A", "V2_B")


class TestPricingAndArchitectureIsolation:
    def test_pricing_service_releases_db_session_before_optimizer_and_reuses_timestamp(self) -> None:
        events: list[str] = []
        open_sessions: set[str] = set()
        sessions_during_opt: list[int] = []

        class _InstrumentedSession:
            def __init__(self, label: str) -> None:
                self.label = label
                open_sessions.add(label)
                events.append(f"open:{label}")

            def close(self) -> None:
                open_sessions.discard(self.label)
                events.append(f"close:{self.label}")

            def commit(self) -> None:
                events.append(f"commit:{self.label}")

            def rollback(self) -> None:
                events.append(f"rollback:{self.label}")

        seq = iter(["snapshot_s", "elig_s", "write_s"])

        def _sf():
            return _InstrumentedSession(next(seq))

        rs, ver, act = _make_orm_bundle(rules_json=[_sample_rule("R30", 300, once_30d=True)])
        repo = _StubRepo()
        repo.set_bundle(rs, ver, act)

        class _SpyRedemptionRepo:
            def list_active_redeemed_rule_ids(self, session, *, rule_set_id, customer_id, include_reserved=True):
                events.append(f"read_elig:{session.label}")
                return frozenset()

        class _SpyQuoteRepo:
            def save_quote(
                self,
                session,
                *,
                rule_set_id,
                rule_set_version_id,
                cart,
                customer,
                evaluated_at,
                optimizer_result,
                config,
                quote_id=None,
            ):
                events.append(f"save_quote:{session.label}:{evaluated_at.isoformat()}")
                return SimpleNamespace(
                    id=uuid.uuid4(),
                    rule_set_id=rule_set_id,
                    rule_set_version_id=rule_set_version_id,
                    evaluated_at=evaluated_at,
                    created_at=evaluated_at,
                )

        from app.engine import optimizer as opt_mod

        real_optimize = opt_mod.optimize_pricing

        def _wrapped_optimize(*args, **kwargs):
            sessions_during_opt.append(len(open_sessions))
            events.append(f"opt:{args[3].isoformat()}")
            return real_optimize(*args, **kwargs)

        cache = RuleSetSnapshotCache(_sf, repo=repo)  # type: ignore[arg-type]
        svc = PricingService(
            _sf,  # type: ignore[arg-type]
            snapshot_cache=cache,
            quote_repo=_SpyQuoteRepo(),  # type: ignore[arg-type]
            redemption_repo=_SpyRedemptionRepo(),  # type: ignore[arg-type]
        )
        cart = Cart(
            currency="USD",
            items=(CartItem(line_id="L1", sku="shirt", category="app", quantity=1, unit_price_minor=1000),),
        )
        fixed_ts = datetime(2026, 9, 1, 10, 30, tzinfo=timezone.utc)
        with patch("app.services.pricing.optimize_pricing", side_effect=_wrapped_optimize):
            res = svc.price_cart(cart=cart, customer_id="c1", evaluated_at=fixed_ts)

        assert res.quote.final_total_minor == 700
        assert sessions_during_opt == [0]
        assert not open_sessions
        assert events == [
            "open:snapshot_s",
            "close:snapshot_s",
            "open:elig_s",
            "read_elig:elig_s",
            "close:elig_s",
            f"opt:{fixed_ts.isoformat()}",
            "open:write_s",
            f"save_quote:write_s:{fixed_ts.isoformat()}",
            "commit:write_s",
            "close:write_s",
        ]

    def test_currency_mismatch_and_persistence_failure_handling(self) -> None:
        rs, ver, act = _make_orm_bundle(currency="USD")
        repo = _StubRepo()
        repo.set_bundle(rs, ver, act)

        write_sessions: list[_DummySession] = []

        def _sf():
            s = _DummySession(name="s")
            write_sessions.append(s)
            return s

        class _FailingQuoteRepo:
            def save_quote(self, *args, **kwargs):
                raise OperationalError("INSERT", {}, Exception("db down"))

        cache = RuleSetSnapshotCache(_sf, repo=repo)  # type: ignore[arg-type]
        svc = PricingService(_sf, snapshot_cache=cache, quote_repo=_FailingQuoteRepo())  # type: ignore[arg-type]

        bad_cart = Cart(
            currency="EUR",
            items=(CartItem(line_id="L1", sku="shirt", category="app", quantity=1, unit_price_minor=1000),),
        )
        with pytest.raises(CurrencyMismatchError):
            svc.price_cart(cart=bad_cart, customer_id="c1")

        ok_cart = Cart(
            currency="USD",
            items=(CartItem(line_id="L1", sku="shirt", category="app", quantity=1, unit_price_minor=1000),),
        )
        with pytest.raises(OperationalError):
            svc.price_cart(cart=ok_cart, customer_id="c1")
        assert write_sessions[-1].rolled_back is True
        assert write_sessions[-1].closed is True

    def test_redemption_service_reserve_signature_forbids_order_id_and_timestamps(self) -> None:
        sig = inspect.signature(RedemptionService.reserve)
        assert "order_id" not in sig.parameters
        assert "reserved_at" not in sig.parameters
        assert "confirmed_at" not in sig.parameters
        assert "expires_at" not in sig.parameters

    def test_pure_engine_has_no_web_or_persistence_imports(self) -> None:
        engine_dir = Path(__file__).resolve().parents[2] / "app" / "engine"
        forbidden_prefixes = ("fastapi", "sqlalchemy", "redis", "app.db", "app.api", "app.services")
        for py_file in sorted(engine_dir.rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        assert not alias.name.startswith(forbidden_prefixes), (
                            f"Forbidden import {alias.name} in {py_file}"
                        )
                elif isinstance(node, ast.ImportFrom) and node.module:
                    assert not node.module.startswith(forbidden_prefixes), (
                        f"Forbidden import {node.module} in {py_file}"
                    )

    def test_invalidate_during_paused_refresh_prevents_stale_republish(self) -> None:
        now_box = [0.0]
        repo = _StubRepo()
        rs_id = uuid.uuid4()
        rs1, ver1, act1 = _make_orm_bundle(
            rs_id=rs_id, version_number=1, rules_json=[_sample_rule("V1", 100)]
        )
        repo.set_bundle(rs1, ver1, act1)

        cache = RuleSetSnapshotCache(
            lambda: _DummySession(),  # type: ignore[arg-type]
            repo=repo,  # type: ignore[arg-type]
            refresh_interval_seconds=10.0,
            clock=lambda: now_box[0],
        )
        assert cache.get_by_id(rs_id).version_number == 1

        # Pause refresh right after DB read has loaded v1 (before republish)
        entered_load = threading.Event()
        resume_load = threading.Event()

        def _paused_hook() -> None:
            entered_load.set()
            assert resume_load.wait(timeout=5.0)

        repo.load_hook = _paused_hook

        with ThreadPoolExecutor(max_workers=2) as pool:
            ref_fut = pool.submit(cache.refresh_by_id, rs_id)
            assert entered_load.wait(timeout=5.0)

            # Invalidate concurrently while v1 refresh is in flight
            cache.invalidate(rs_id)
            assert cache.peek_by_id(rs_id) is None

            # Advance DB to v2 and clear pause hook, then let paused v1 refresh finish
            rs2, ver2, act2 = _make_orm_bundle(
                rs_id=rs_id, version_number=2, rules_json=[_sample_rule("V2", 300)]
            )
            repo.load_hook = None
            repo.set_bundle(rs2, ver2, act2)
            resume_load.set()
            ref_fut.result(timeout=5.0)

        # Paused refresh MUST NOT republish invalidated v1 snapshot!
        assert cache.peek_by_id(rs_id) is None
        assert cache.peek_by_code("default") is None

        # Next read treats it as a clean cache miss and loads v2
        fresh = cache.get_by_id(rs_id)
        assert fresh.version_number == 2
        assert [r.rule_id for r in fresh.rules] == ["V2"]

    def test_refresh_all_partial_failure_updates_valid_and_retains_failed_snapshot(self) -> None:
        repo = _StubRepo()
        rs_ok_id = uuid.uuid4()
        rs_bad_id = uuid.uuid4()

        rs_ok_1, ver_ok_1, act_ok_1 = _make_orm_bundle(
            rs_id=rs_ok_id, code="rs-ok", version_number=1, rules_json=[_sample_rule("OK1", 100)]
        )
        rs_bad_1, ver_bad_1, act_bad_1 = _make_orm_bundle(
            rs_id=rs_bad_id, code="rs-bad", version_number=1, rules_json=[_sample_rule("BAD1", 200)]
        )
        repo.set_bundle(rs_ok_1, ver_ok_1, act_ok_1)
        repo.set_bundle(rs_bad_1, ver_bad_1, act_bad_1)

        cache = RuleSetSnapshotCache(
            lambda: _DummySession(),  # type: ignore[arg-type]
            repo=repo,  # type: ignore[arg-type]
            refresh_interval_seconds=60.0,
        )
        assert cache.get_by_id(rs_ok_id).version_number == 1
        assert cache.get_by_id(rs_bad_id).version_number == 1

        # Update rs-ok to valid v2; corrupt rs-bad v2 with tampered SHA
        rs_ok_2, ver_ok_2, act_ok_2 = _make_orm_bundle(
            rs_id=rs_ok_id, code="rs-ok", version_number=2, rules_json=[_sample_rule("OK2", 350)]
        )
        rs_bad_2, ver_bad_2, act_bad_2 = _make_orm_bundle(
            rs_id=rs_bad_id, code="rs-bad", version_number=2, tamper_hash=True
        )
        repo.set_bundle(rs_ok_2, ver_ok_2, act_ok_2)
        repo.set_bundle(rs_bad_2, ver_bad_2, act_bad_2)

        summary = cache.refresh_all()
        assert rs_ok_id in summary.refreshed_rule_set_ids
        assert rs_bad_id in summary.failed_rule_sets
        assert "SnapshotIntegrityError" in summary.failed_rule_sets[rs_bad_id]

        assert cache.get_by_id(rs_ok_id).version_number == 2
        assert cache.get_by_id(rs_bad_id).version_number == 1
        assert [r.rule_id for r in cache.get_by_id(rs_bad_id).rules] == ["BAD1"]

    def test_failed_refresh_never_exposes_partial_snapshot_and_concurrent_readers_cannot_mutate_index(
        self,
    ) -> None:
        rs, ver, act = _make_orm_bundle(rules_json=[_sample_rule("R1", 200)])
        repo = _StubRepo()
        repo.set_bundle(rs, ver, act)

        cache = RuleSetSnapshotCache(
            lambda: _DummySession(),  # type: ignore[arg-type]
            repo=repo,  # type: ignore[arg-type]
            refresh_interval_seconds=60.0,
        )
        snap = cache.get_by_code("default")
        assert isinstance(snap.compiled_index.by_sku, MappingProxyType)
        assert isinstance(snap.compiled_index.by_category, MappingProxyType)

        # Readers share the cached snapshot concurrently and cannot mutate its indexes.
        def _reader_attempt_mutation() -> str:
            s = cache.get_by_id(rs.id)
            try:
                s.compiled_index.by_sku["shirt"] = ()  # type: ignore[index]
            except TypeError:
                return "read_only_ok"
            return "mutated"

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [f.result(timeout=5.0) for f in [pool.submit(_reader_attempt_mutation) for _ in range(8)]]
        assert results == ["read_only_ok"] * 8

        # Partial failure during compilation (valid JSON schema -> fail inside CompiledRuleIndex) never corrupts cache
        rs2, ver2, act2 = _make_orm_bundle(
            rs_id=rs.id, version_number=2, rules_json=[_sample_rule("R2", 500)]
        )
        repo.set_bundle(rs2, ver2, act2)
        with patch(
            "app.services.snapshot_cache.CompiledRuleIndex.from_snapshot",
            side_effect=RuntimeError("boom mid compile"),
        ):
            with pytest.raises(RuntimeError, match="boom mid compile"):
                cache.refresh_by_id(rs.id)
        assert cache.peek_by_id(rs.id) is snap
        assert cache.peek_by_id(rs.id).version_number == 1  # type: ignore[union-attr]

    def test_input_validation_across_services_repositories_and_optimizer_config(self) -> None:
        cart = Cart(
            currency="USD",
            items=(CartItem(line_id="L1", sku="shirt", category="app", quantity=1, unit_price_minor=1000),),
        )
        rs, ver, act = _make_orm_bundle(currency="USD")
        repo = _StubRepo()
        repo.set_bundle(rs, ver, act)
        cache = RuleSetSnapshotCache(lambda: _DummySession(), repo=repo)  # type: ignore[arg-type]
        pricing = PricingService(lambda: _DummySession(), snapshot_cache=cache)  # type: ignore[arg-type]
        red_svc = RedemptionService(lambda: _DummySession())  # type: ignore[arg-type]
        red_repo = RedemptionRepository()
        rs_repo = RuleSetRepository()

        with pytest.raises(CartValidationError, match="branch_id"):
            pricing.price_cart(cart=cart, customer_id="c1", branch_id="   ")
        with pytest.raises(CartValidationError, match="customer_id"):
            pricing.price_cart(cart=cart, customer_id="   ")
        with pytest.raises(RuleValidationError, match="rule_set_code"):
            pricing.price_cart(cart=cart, customer_id="c1", rule_set_code="  ")

        for bad_t in (float("nan"), float("inf"), float("-inf"), 0.0, -5.0):
            with pytest.raises((ValidationError, ValueError)):
                PersistedOptimizerConfig(max_nodes=100, max_time_ms=bad_t)
            with pytest.raises(RuleValidationError, match="max_time_ms"):
                pricing.price_cart(cart=cart, customer_id="c1", max_time_ms=bad_t)

        # Direct RedemptionService / Repository blank validation
        with pytest.raises(CartValidationError, match="branch_id"):
            red_svc.reserve(rule_set_code="default", customer_id="c1", rule_id="R1", branch_id="   ")
        with pytest.raises(CartValidationError, match="customer_id"):
            red_svc.reserve(rule_set_code="default", customer_id="   ", rule_id="R1")
        with pytest.raises(RuleValidationError, match="rule_id"):
            red_svc.reserve(rule_set_code="default", customer_id="c1", rule_id="  ")
        with pytest.raises(CartValidationError, match="order_id"):
            red_svc.confirm(redemption_id=uuid.uuid4(), order_id="   ")

        dummy_s = _DummySession()
        with pytest.raises(CartValidationError, match="branch_id"):
            red_repo.reserve(
                dummy_s,  # type: ignore[arg-type]
                rule_set_id=uuid.uuid4(),
                rule_set_version_id=uuid.uuid4(),
                customer_id="c1",
                rule_id="R1",
                branch_id="   ",
            )
        with pytest.raises(CartValidationError, match="customer_id"):
            red_repo.reserve(
                dummy_s,  # type: ignore[arg-type]
                rule_set_id=uuid.uuid4(),
                rule_set_version_id=uuid.uuid4(),
                customer_id="   ",
                rule_id="R1",
            )
        with pytest.raises(RuleValidationError, match="rule_id"):
            red_repo.reserve(
                dummy_s,  # type: ignore[arg-type]
                rule_set_id=uuid.uuid4(),
                rule_set_version_id=uuid.uuid4(),
                customer_id="c1",
                rule_id="   ",
            )
        with pytest.raises(CartValidationError, match="order_id"):
            red_repo.confirm(dummy_s, redemption_id=uuid.uuid4(), order_id="  ")  # type: ignore[arg-type]
        with pytest.raises(RuleValidationError):
            rs_repo.list_versions(dummy_s, rule_set_id=uuid.uuid4(), limit=0)  # type: ignore[arg-type]
