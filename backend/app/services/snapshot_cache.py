"""Immutable published ruleset snapshots and thread-safe atomic cache."""

from __future__ import annotations

import logging
import math
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.exceptions import RuleValidationError, SnapshotIntegrityError
from app.db.models import RuleSetActivationModel, RuleSetModel, RuleSetVersionModel
from app.db.repositories.rule_sets import RuleSetRepository, canonical_rules_sha256
from app.db.session import SessionLocal
from app.domain.promotions import PromotionRule, RuleSetSnapshot, parse_rule_set_snapshot
from app.engine.rule_index import CompiledRuleIndex
from app.engine.version import ENGINE_VERSION, get_engine_identity

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CompiledRuleSetSnapshot:
    """Immutable runtime representation of one published rule-set version.

    Holds validated domain rules, precompiled SKU/category/order buckets, and
    engine identity with zero SQLAlchemy ORM references or mutable state.
    """

    rule_set_id: uuid.UUID
    rule_set_code: str
    version_id: uuid.UUID
    version_number: int
    content_sha256: str
    currency: str
    rules: tuple[PromotionRule, ...]
    compiled_index: CompiledRuleIndex
    has_once_per_30_days: bool
    engine_version: str
    engine_build_id: str
    published_at: datetime
    published_by: str
    created_by: str
    created_at: datetime

    @classmethod
    def from_models(
        cls,
        *,
        rule_set: RuleSetModel,
        version: RuleSetVersionModel,
        activation: RuleSetActivationModel,
        validated_snapshot: RuleSetSnapshot | None = None,
        verify_hash: bool = True,
        expected_engine_version: str = ENGINE_VERSION,
    ) -> CompiledRuleSetSnapshot:
        """Convert persisted ORM rows into an immutable validated runtime snapshot."""
        if (
            version.rule_set_id != rule_set.id
            or activation.rule_set_id != rule_set.id
            or activation.active_version_id != version.id
            or activation.active_version_number != version.version_number
        ):
            raise SnapshotIntegrityError(
                f"Published version/activation lineage mismatch for rule_set_id={rule_set.id}"
            )
        if version.currency != rule_set.currency:
            raise SnapshotIntegrityError(
                f"RuleSetVersion {version.id} currency {version.currency} != rule set {rule_set.currency}"
            )

        ident = get_engine_identity()
        if ident.engine_version != expected_engine_version:
            raise SnapshotIntegrityError(
                f"Incompatible engine version {ident.engine_version!r} "
                f"(expected {expected_engine_version!r})"
            )

        raw_rules = version.rules_json
        if not isinstance(raw_rules, list):
            raise RuleValidationError(
                f"RuleSetVersion {version.id} rules_json must be a JSON array"
            )

        domain_snapshot = (
            validated_snapshot
            if validated_snapshot is not None
            else parse_rule_set_snapshot(
                {
                    "version": version.version_number,
                    "currency": version.currency,
                    "rules": list(raw_rules),
                }
            )
        )
        if (
            domain_snapshot.version != version.version_number
            or domain_snapshot.currency != version.currency
        ):
            raise SnapshotIntegrityError(
                f"RuleSetVersion {version.id} header does not match parsed snapshot"
            )

        if verify_hash:
            actual_sha = canonical_rules_sha256(
                version.version_number,
                version.currency,
                list(raw_rules),
            )
            if actual_sha != version.content_sha256:
                raise SnapshotIntegrityError(
                    f"RuleSetVersion {version.id} content_sha256 verification failed"
                )

        compiled_index = CompiledRuleIndex.from_snapshot(domain_snapshot)
        rules_tuple = tuple(compiled_index.rules_ordered)

        return cls(
            rule_set_id=rule_set.id,
            rule_set_code=rule_set.code,
            version_id=version.id,
            version_number=version.version_number,
            content_sha256=version.content_sha256,
            currency=version.currency,
            rules=rules_tuple,
            compiled_index=compiled_index,
            has_once_per_30_days=any(
                r.customer_eligibility.once_per_30_days for r in rules_tuple
            ),
            engine_version=ident.engine_version,
            engine_build_id=ident.engine_build_id,
            published_at=activation.published_at,
            published_by=activation.published_by,
            created_by=version.created_by,
            created_at=version.created_at,
        )


@dataclass(frozen=True, slots=True)
class _CacheEntry:
    snapshot: CompiledRuleSetSnapshot
    loaded_at_monotonic: float


@dataclass(frozen=True, slots=True)
class CacheRefreshResult:
    """Summary of a bulk active-ruleset cache refresh cycle."""

    refreshed_rule_set_ids: tuple[uuid.UUID, ...]
    failed_rule_sets: dict[uuid.UUID, str]


class RuleSetSnapshotCache:
    """Thread-safe copy-on-write snapshot cache keyed by logical rule_set_id.

    Consistency model:
    - Each cached snapshot is an immutable, complete published version.
    - Refreshes validate and compile a new snapshot completely in a short-lived DB
      session, close the DB session, and atomically swap the cache reference.
    - Concurrent readers never observe partially updated snapshots or mixed versions,
      though readers may briefly observe the complete previous version until refresh
      interval expiration or an explicit publish-triggered refresh completes.
    - Failed refreshes retain any previously cached valid snapshot.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session] = SessionLocal,
        *,
        repo: RuleSetRepository | None = None,
        refresh_interval_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        interval = (
            settings.rule_cache_refresh_interval_seconds
            if refresh_interval_seconds is None
            else refresh_interval_seconds
        )
        if not math.isfinite(interval) or interval <= 0.0:
            raise ValueError("refresh_interval_seconds must be a finite positive number")

        self._session_factory = session_factory
        self._repo = repo or RuleSetRepository()
        self._refresh_interval_seconds = float(interval)
        self._clock = clock

        self._state_lock = threading.Lock()
        self._refresh_lock = threading.RLock()
        self._by_id: dict[uuid.UUID, _CacheEntry] = {}
        self._code_to_id: dict[str, uuid.UUID] = {}
        self._invalidate_seq: int = 0
        self._last_invalidated_seq: dict[uuid.UUID, int] = {}

    @property
    def refresh_interval_seconds(self) -> float:
        return self._refresh_interval_seconds

    def _is_fresh(self, entry: _CacheEntry, now_monotonic: float) -> bool:
        return (now_monotonic - entry.loaded_at_monotonic) < self._refresh_interval_seconds

    def peek_by_id(self, rule_set_id: uuid.UUID) -> CompiledRuleSetSnapshot | None:
        with self._state_lock:
            entry = self._by_id.get(rule_set_id)
            return entry.snapshot if entry is not None else None

    def peek_by_code(self, code: str) -> CompiledRuleSetSnapshot | None:
        cleaned = code.strip()
        if not cleaned:
            return None
        with self._state_lock:
            rs_id = self._code_to_id.get(cleaned)
            if rs_id is None:
                return None
            entry = self._by_id.get(rs_id)
            return entry.snapshot if entry is not None else None

    def _publish_snapshot(
        self,
        snapshot: CompiledRuleSetSnapshot,
        *,
        expected_invalidate_seq: int,
    ) -> bool:
        loaded_at = self._clock()
        entry = _CacheEntry(snapshot=snapshot, loaded_at_monotonic=loaded_at)
        with self._state_lock:
            if (
                self._last_invalidated_seq.get(snapshot.rule_set_id, 0)
                > expected_invalidate_seq
            ):
                logger.info(
                    "Skipping cache publish for rule_set_id=%s because invalidate() ran concurrently",
                    snapshot.rule_set_id,
                )
                return False

            next_by_id = dict(self._by_id)
            next_code_to_id = dict(self._code_to_id)

            prev_entry = next_by_id.get(snapshot.rule_set_id)
            if (
                prev_entry is not None
                and prev_entry.snapshot.rule_set_code != snapshot.rule_set_code
            ):
                if next_code_to_id.get(prev_entry.snapshot.rule_set_code) == snapshot.rule_set_id:
                    next_code_to_id.pop(prev_entry.snapshot.rule_set_code, None)

            next_by_id[snapshot.rule_set_id] = entry
            next_code_to_id[snapshot.rule_set_code] = snapshot.rule_set_id

            self._by_id = next_by_id
            self._code_to_id = next_code_to_id
            return True

    def _load_snapshot_by_id(self, rule_set_id: uuid.UUID) -> CompiledRuleSetSnapshot:
        session = self._session_factory()
        try:
            rs_row, version_row, activation_row, domain_snap = (
                self._repo.get_active_version_by_id(
                    session, rule_set_id=rule_set_id, verify_hash=True
                )
            )
            return CompiledRuleSetSnapshot.from_models(
                rule_set=rs_row,
                version=version_row,
                activation=activation_row,
                validated_snapshot=domain_snap,
                verify_hash=True,
            )
        finally:
            session.close()

    def _load_snapshot_by_code(self, code: str) -> CompiledRuleSetSnapshot:
        session = self._session_factory()
        try:
            rs_row, version_row, activation_row, domain_snap = (
                self._repo.get_active_version_by_code(
                    session, code=code, verify_hash=True
                )
            )
            return CompiledRuleSetSnapshot.from_models(
                rule_set=rs_row,
                version=version_row,
                activation=activation_row,
                validated_snapshot=domain_snap,
                verify_hash=True,
            )
        finally:
            session.close()

    def get_by_id(self, rule_set_id: uuid.UUID) -> CompiledRuleSetSnapshot:
        """Return an immutable active snapshot by rule_set_id, refreshing if stale."""
        now = self._clock()
        with self._state_lock:
            cached = self._by_id.get(rule_set_id)
            if cached is not None and self._is_fresh(cached, now):
                return cached.snapshot

        with self._refresh_lock:
            now = self._clock()
            with self._state_lock:
                cached = self._by_id.get(rule_set_id)
                if cached is not None and self._is_fresh(cached, now):
                    return cached.snapshot
                start_seq = self._invalidate_seq
            try:
                snap = self._load_snapshot_by_id(rule_set_id)
            except Exception as exc:
                with self._state_lock:
                    live_prior = self._by_id.get(rule_set_id)
                if live_prior is not None:
                    logger.warning(
                        "Snapshot refresh failed for rule_set_id=%s; retaining previous version %s: %s",
                        rule_set_id,
                        live_prior.snapshot.version_number,
                        exc,
                    )
                    return live_prior.snapshot
                raise
            self._publish_snapshot(snap, expected_invalidate_seq=start_seq)
            return snap

    def get_by_code(self, code: str = "default") -> CompiledRuleSetSnapshot:
        """Return an immutable active snapshot by rule-set code, refreshing if stale."""
        cleaned = code.strip()
        if not cleaned:
            raise RuleValidationError("rule_set_code must be non-empty")

        now = self._clock()
        with self._state_lock:
            rs_id = self._code_to_id.get(cleaned)
            cached = self._by_id.get(rs_id) if rs_id is not None else None
            if cached is not None and self._is_fresh(cached, now):
                return cached.snapshot

        with self._refresh_lock:
            now = self._clock()
            with self._state_lock:
                rs_id = self._code_to_id.get(cleaned)
                cached = self._by_id.get(rs_id) if rs_id is not None else None
                if cached is not None and self._is_fresh(cached, now):
                    return cached.snapshot
                start_seq = self._invalidate_seq
            try:
                snap = self._load_snapshot_by_code(cleaned)
            except Exception as exc:
                with self._state_lock:
                    cur_id = self._code_to_id.get(cleaned)
                    live_prior = self._by_id.get(cur_id) if cur_id is not None else None
                if live_prior is not None:
                    logger.warning(
                        "Snapshot refresh failed for code=%r; retaining previous version %s: %s",
                        cleaned,
                        live_prior.snapshot.version_number,
                        exc,
                    )
                    return live_prior.snapshot
                raise
            self._publish_snapshot(snap, expected_invalidate_seq=start_seq)
            return snap

    def refresh_by_id(
        self,
        rule_set_id: uuid.UUID,
        *,
        raise_on_error: bool = True,
    ) -> CompiledRuleSetSnapshot:
        """Force reload of the active snapshot for one ruleset; retains prior valid entry on failure."""
        with self._refresh_lock:
            with self._state_lock:
                start_seq = self._invalidate_seq
            try:
                snap = self._load_snapshot_by_id(rule_set_id)
            except Exception as exc:
                with self._state_lock:
                    live_prior = self._by_id.get(rule_set_id)
                if live_prior is not None and not raise_on_error:
                    logger.warning(
                        "Explicit refresh failed for rule_set_id=%s; retaining v%s: %s",
                        rule_set_id,
                        live_prior.snapshot.version_number,
                        exc,
                    )
                    return live_prior.snapshot
                raise
            self._publish_snapshot(snap, expected_invalidate_seq=start_seq)
            return snap

    def refresh_by_code(
        self,
        code: str = "default",
        *,
        raise_on_error: bool = True,
    ) -> CompiledRuleSetSnapshot:
        """Force reload of the active snapshot for one ruleset by code; retains prior valid entry on failure."""
        cleaned = code.strip()
        if not cleaned:
            raise RuleValidationError("rule_set_code must be non-empty")

        with self._refresh_lock:
            with self._state_lock:
                start_seq = self._invalidate_seq
            try:
                snap = self._load_snapshot_by_code(cleaned)
            except Exception as exc:
                with self._state_lock:
                    cur_id = self._code_to_id.get(cleaned)
                    live_prior = self._by_id.get(cur_id) if cur_id is not None else None
                if live_prior is not None and not raise_on_error:
                    logger.warning(
                        "Explicit refresh failed for code=%r; retaining v%s: %s",
                        cleaned,
                        live_prior.snapshot.version_number,
                        exc,
                    )
                    return live_prior.snapshot
                raise
            self._publish_snapshot(snap, expected_invalidate_seq=start_seq)
            return snap

    def refresh_all(self) -> CacheRefreshResult:
        """Refresh all active published rulesets discovered in PostgreSQL.

        Each ruleset is validated independently and published atomically; a failure
        for one ruleset preserves its prior valid snapshot while updating all others.
        """
        with self._refresh_lock:
            session = self._session_factory()
            try:
                active_ids = self._repo.list_active_rule_set_ids(session)
            finally:
                session.close()

            with self._state_lock:
                known_ids = list(dict.fromkeys([*active_ids, *self._by_id.keys()]))

        refreshed: list[uuid.UUID] = []
        failed: dict[uuid.UUID, str] = {}
        for rs_id in known_ids:
            try:
                self.refresh_by_id(rs_id, raise_on_error=True)
                refreshed.append(rs_id)
            except Exception as exc:
                logger.warning(
                    "Bulk cache refresh failed for rule_set_id=%s (prior snapshot retained if present): %s",
                    rs_id,
                    exc,
                )
                failed[rs_id] = f"{type(exc).__name__}: {exc}"

        return CacheRefreshResult(
            refreshed_rule_set_ids=tuple(refreshed),
            failed_rule_sets=failed,
        )

    def invalidate(self, rule_set_id: uuid.UUID) -> None:
        """Atomically remove any cached entry for a ruleset ID and supersede in-flight refreshes."""
        with self._state_lock:
            self._invalidate_seq += 1
            self._last_invalidated_seq[rule_set_id] = self._invalidate_seq
            next_by_id = dict(self._by_id)
            next_code_to_id = dict(self._code_to_id)
            removed = next_by_id.pop(rule_set_id, None)
            if removed is not None:
                if next_code_to_id.get(removed.snapshot.rule_set_code) == rule_set_id:
                    next_code_to_id.pop(removed.snapshot.rule_set_code, None)
            self._by_id = next_by_id
            self._code_to_id = next_code_to_id
