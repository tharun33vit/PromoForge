"""Application service for draft rule sets, immutable snapshots, and atomic publishing."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import NotFoundError
from app.db.models import RuleSetActivationModel, RuleSetModel, RuleSetVersionModel
from app.db.repositories.rule_sets import RuleSetRepository
from app.db.session import SessionLocal
from app.domain.promotions import PromotionRule, RuleSetSnapshot
from app.services.snapshot_cache import RuleSetSnapshotCache

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RuleSetState:
    """Draft workspace state paired with its optional active version pointer."""

    rule_set: RuleSetModel
    active_version: RuleSetActivationModel | None


@dataclass(frozen=True, slots=True)
class PublishRuleSetResult:
    """Result of committing/publishing an immutable rule-set version."""

    rule_set: RuleSetModel
    version: RuleSetVersionModel
    activation: RuleSetActivationModel


@dataclass(frozen=True, slots=True)
class VersionHistoryPage:
    """Paginated immutable version history for a rule set."""

    rule_set: RuleSetModel
    total: int
    limit: int
    offset: int
    versions: tuple[RuleSetVersionModel, ...]


@dataclass(frozen=True, slots=True)
class ActiveRuleSetBundle:
    """Verified active published version with activation pointer and rules."""

    rule_set: RuleSetModel
    version: RuleSetVersionModel
    activation: RuleSetActivationModel
    snapshot: RuleSetSnapshot


@dataclass(frozen=True, slots=True)
class RuleSetListPage:
    """Paginated list of rule sets paired with active version pointers."""

    total: int
    limit: int
    offset: int
    items: tuple[RuleSetState, ...]


@dataclass(frozen=True, slots=True)
class HistoricalRuleSetVersionBundle:
    """Verified historical immutable rule-set version with active flag."""

    rule_set: RuleSetModel
    version: RuleSetVersionModel
    active_version: RuleSetActivationModel | None
    snapshot: RuleSetSnapshot


def _serialize_draft_rules(
    draft_rules: Sequence[PromotionRule | dict[str, Any]],
) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for item in draft_rules:
        if isinstance(item, BaseModel):
            payloads.append(item.model_dump(mode="json"))
        else:
            payloads.append(item)
    return payloads


class RuleSetService:
    """Orchestrates rule-set draft edits, publishing transactions, and cache updates."""

    def __init__(
        self,
        session_factory: sessionmaker[Session] = SessionLocal,
        *,
        repo: RuleSetRepository | None = None,
        snapshot_cache: RuleSetSnapshotCache | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._repo = repo or RuleSetRepository()
        self._snapshot_cache = snapshot_cache

    def _run_in_tx(self, fn: Callable[[Session], Any]) -> Any:
        session = self._session_factory()
        try:
            result = fn(session)
            session.commit()
            return result
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def _run_readonly(self, fn: Callable[[Session], Any]) -> Any:
        session = self._session_factory()
        try:
            return fn(session)
        finally:
            session.close()

    def create_rule_set(
        self,
        *,
        code: str,
        name: str,
        currency: str = "USD",
        draft_rules: Sequence[PromotionRule | dict[str, Any]] = (),
    ) -> RuleSetState:
        raw_rules = _serialize_draft_rules(draft_rules)

        def _op(session: Session) -> RuleSetState:
            rs = self._repo.create_rule_set(
                session,
                code=code,
                name=name,
                currency=currency,
                draft_rules=raw_rules,
            )
            return RuleSetState(rule_set=rs, active_version=None)

        return self._run_in_tx(_op)

    def get_rule_set_by_id(self, rule_set_id: uuid.UUID) -> RuleSetState:
        def _op(session: Session) -> RuleSetState:
            rs = self._repo.get_by_id(session, rule_set_id)
            activation = self._repo.get_activation(session, rule_set_id=rs.id)
            return RuleSetState(rule_set=rs, active_version=activation)

        return self._run_readonly(_op)

    def get_rule_set_by_code(self, code: str) -> RuleSetState:
        def _op(session: Session) -> RuleSetState:
            rs = self._repo.get_by_code(session, code)
            activation = self._repo.get_activation(session, rule_set_id=rs.id)
            return RuleSetState(rule_set=rs, active_version=activation)

        return self._run_readonly(_op)

    def list_rule_sets(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> RuleSetListPage:
        def _op(session: Session) -> RuleSetListPage:
            total, pairs = self._repo.list_rule_sets(
                session, limit=limit, offset=offset
            )
            items = tuple(
                RuleSetState(rule_set=rs, active_version=act) for rs, act in pairs
            )
            return RuleSetListPage(
                total=total,
                limit=limit,
                offset=offset,
                items=items,
            )

        return self._run_readonly(_op)

    def update_draft_by_code(
        self,
        *,
        code: str,
        expected_revision: int,
        draft_rules: Sequence[PromotionRule | dict[str, Any]],
        name: str | None = None,
    ) -> RuleSetState:
        raw_rules = _serialize_draft_rules(draft_rules)

        def _op(session: Session) -> RuleSetState:
            existing = self._repo.get_by_code(session, code)
            rs = self._repo.update_draft(
                session,
                rule_set_id=existing.id,
                expected_revision=expected_revision,
                draft_rules=raw_rules,
                name=name,
            )
            activation = self._repo.get_activation(session, rule_set_id=rs.id)
            return RuleSetState(rule_set=rs, active_version=activation)

        return self._run_in_tx(_op)

    def update_draft(
        self,
        *,
        rule_set_id: uuid.UUID,
        expected_revision: int,
        draft_rules: Sequence[PromotionRule | dict[str, Any]],
        name: str | None = None,
    ) -> RuleSetState:
        raw_rules = _serialize_draft_rules(draft_rules)

        def _op(session: Session) -> RuleSetState:
            rs = self._repo.update_draft(
                session,
                rule_set_id=rule_set_id,
                expected_revision=expected_revision,
                draft_rules=raw_rules,
                name=name,
            )
            activation = self._repo.get_activation(session, rule_set_id=rs.id)
            return RuleSetState(rule_set=rs, active_version=activation)

        return self._run_in_tx(_op)

    def publish_draft(
        self,
        *,
        rule_set_id: uuid.UUID,
        published_by: str = "system",
    ) -> PublishRuleSetResult:
        """Commit current draft as a new immutable version, activate it, and refresh cache."""

        def _op(session: Session) -> PublishRuleSetResult:
            version = self._repo.commit_version(
                session,
                rule_set_id=rule_set_id,
                created_by=published_by,
                publish=True,
            )
            rs = self._repo.get_by_id(session, rule_set_id)
            activation = self._repo.get_activation(session, rule_set_id=rule_set_id)
            if activation is None or activation.active_version_id != version.id:
                raise NotFoundError(
                    f"Activation missing after publish for rule_set_id={rule_set_id}"
                )
            return PublishRuleSetResult(
                rule_set=rs, version=version, activation=activation
            )

        published = self._run_in_tx(_op)
        self._refresh_cache_after_publish(published.rule_set.id)
        return published

    def publish_version(
        self,
        *,
        rule_set_id: uuid.UUID,
        version_id: uuid.UUID,
        published_by: str = "system",
    ) -> PublishRuleSetResult:
        """Activate an existing immutable version and refresh cache."""

        def _op(session: Session) -> PublishRuleSetResult:
            activation = self._repo.publish_version(
                session,
                rule_set_id=rule_set_id,
                version_id=version_id,
                published_by=published_by,
            )
            rs = self._repo.get_by_id(session, rule_set_id)
            version, _ = self._repo.get_version(
                session, version_id=version_id, verify_hash=True
            )
            return PublishRuleSetResult(
                rule_set=rs, version=version, activation=activation
            )

        published = self._run_in_tx(_op)
        self._refresh_cache_after_publish(published.rule_set.id)
        return published

    def publish_draft_by_code(
        self,
        *,
        code: str,
        published_by: str = "system",
    ) -> PublishRuleSetResult:
        """Commit and activate draft by logical rule-set code and refresh cache."""

        def _op(session: Session) -> PublishRuleSetResult:
            existing = self._repo.get_by_code(session, code)
            version = self._repo.commit_version(
                session,
                rule_set_id=existing.id,
                created_by=published_by,
                publish=True,
            )
            rs = self._repo.get_by_id(session, existing.id)
            activation = self._repo.get_activation(session, rule_set_id=existing.id)
            if activation is None or activation.active_version_id != version.id:
                raise NotFoundError(
                    f"Activation missing after publish for rule_set code={code!r}"
                )
            return PublishRuleSetResult(
                rule_set=rs, version=version, activation=activation
            )

        published = self._run_in_tx(_op)
        self._refresh_cache_after_publish(published.rule_set.id)
        return published

    def publish_version_by_code(
        self,
        *,
        code: str,
        version_id: uuid.UUID,
        published_by: str = "system",
    ) -> PublishRuleSetResult:
        """Activate an existing immutable version by rule-set code and refresh cache."""

        def _op(session: Session) -> PublishRuleSetResult:
            existing = self._repo.get_by_code(session, code)
            activation = self._repo.publish_version(
                session,
                rule_set_id=existing.id,
                version_id=version_id,
                published_by=published_by,
            )
            rs = self._repo.get_by_id(session, existing.id)
            version, _ = self._repo.get_version(
                session, version_id=version_id, verify_hash=True
            )
            return PublishRuleSetResult(
                rule_set=rs, version=version, activation=activation
            )

        published = self._run_in_tx(_op)
        self._refresh_cache_after_publish(published.rule_set.id)
        return published

    def list_versions_by_code(
        self,
        *,
        code: str,
        limit: int = 50,
        offset: int = 0,
    ) -> VersionHistoryPage:
        def _op(session: Session) -> VersionHistoryPage:
            rs = self._repo.get_by_code(session, code)
            total, rows = self._repo.list_versions(
                session, rule_set_id=rs.id, limit=limit, offset=offset
            )
            return VersionHistoryPage(
                rule_set=rs,
                total=total,
                limit=limit,
                offset=offset,
                versions=tuple(rows),
            )

        return self._run_readonly(_op)

    def get_version_by_code_and_number(
        self,
        *,
        code: str,
        version_number: int,
    ) -> HistoricalRuleSetVersionBundle:
        def _op(session: Session) -> HistoricalRuleSetVersionBundle:
            rs, version, activation, snapshot = self._repo.get_version_by_code_and_number(
                session,
                code=code,
                version_number=version_number,
                verify_hash=True,
            )
            return HistoricalRuleSetVersionBundle(
                rule_set=rs,
                version=version,
                active_version=activation,
                snapshot=snapshot,
            )

        return self._run_readonly(_op)

    def _refresh_cache_after_publish(self, rule_set_id: uuid.UUID) -> None:
        if self._snapshot_cache is None:
            return
        try:
            self._snapshot_cache.refresh_by_id(rule_set_id, raise_on_error=False)
        except Exception as exc:
            # DB publish succeeded; keep any prior valid snapshot safely rather than crashing caller.
            logger.warning(
                "Post-publish snapshot cache refresh failed for rule_set_id=%s: %s",
                rule_set_id,
                exc,
            )

    def list_versions(
        self,
        *,
        rule_set_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> VersionHistoryPage:
        def _op(session: Session) -> VersionHistoryPage:
            rs = self._repo.get_by_id(session, rule_set_id)
            total, rows = self._repo.list_versions(
                session, rule_set_id=rule_set_id, limit=limit, offset=offset
            )
            return VersionHistoryPage(
                rule_set=rs,
                total=total,
                limit=limit,
                offset=offset,
                versions=tuple(rows),
            )

        return self._run_readonly(_op)

    def get_active_version_by_id(
        self, rule_set_id: uuid.UUID
    ) -> ActiveRuleSetBundle:
        def _op(session: Session) -> ActiveRuleSetBundle:
            rs, version, activation, snapshot = self._repo.get_active_version_by_id(
                session, rule_set_id=rule_set_id, verify_hash=True
            )
            return ActiveRuleSetBundle(
                rule_set=rs, version=version, activation=activation, snapshot=snapshot
            )

        return self._run_readonly(_op)

    def get_active_version_by_code(
        self, code: str = "default"
    ) -> ActiveRuleSetBundle:
        def _op(session: Session) -> ActiveRuleSetBundle:
            rs, version, activation, snapshot = self._repo.get_active_version_by_code(
                session, code=code, verify_hash=True
            )
            return ActiveRuleSetBundle(
                rule_set=rs, version=version, activation=activation, snapshot=snapshot
            )

        return self._run_readonly(_op)
