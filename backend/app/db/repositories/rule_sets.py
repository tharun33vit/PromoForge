"""Rule-set workspace, immutable snapshot versioning, and atomic publishing repository."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.exceptions import (
    DraftRevisionConflictError,
    NotFoundError,
    RuleValidationError,
    SnapshotIntegrityError,
)
from app.db.models import RuleSetActivationModel, RuleSetModel, RuleSetVersionModel
from app.domain.promotions import (
    RuleSetSnapshot,
    parse_promotion_rule,
    parse_rule_set_snapshot,
)
from app.engine.rule_index import CompiledRuleIndex
from app.financial.money import validate_currency


def canonical_rules_sha256(
    version_number: int,
    currency: str,
    rules_payload: Sequence[dict[str, Any]],
) -> str:
    """Compute canonical SHA-256 hex digest over validated rules and snapshot header."""
    snapshot = parse_rule_set_snapshot(
        {
            "version": version_number,
            "currency": currency,
            "rules": list(rules_payload),
        }
    )
    normalized = json.dumps(
        [r.model_dump(mode="json") for r in snapshot.rules],
        sort_keys=True,
        separators=(",", ":"),
    )
    canonical_payload = f"v={snapshot.version}|ccy={snapshot.currency}|{normalized}"
    return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()


def _validate_draft_rules(currency: str, draft_rules: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    seen_ids: set[str] = set()
    validated: list[dict[str, Any]] = []
    for raw in draft_rules:
        if not isinstance(raw, dict):
            raise RuleValidationError("Each rule entry must be a JSON object")
        rule = parse_promotion_rule(raw)
        if rule.rule_id in seen_ids:
            raise RuleValidationError(f"Duplicate rule_id in draft: {rule.rule_id!r}")
        seen_ids.add(rule.rule_id)
        if rule.currency != currency:
            raise RuleValidationError(
                f"Rule {rule.rule_id!r} currency {rule.currency} != rule set currency {currency}"
            )
        validated.append(rule.model_dump(mode="json"))
    return validated


class RuleSetRepository:
    """Persistence adapter for draft rule sets, immutable versions, and active pointer swaps."""

    def create_rule_set(
        self,
        session: Session,
        *,
        code: str,
        name: str,
        currency: str = "USD",
        draft_rules: Sequence[dict[str, Any]] = (),
    ) -> RuleSetModel:
        cleaned_code = code.strip()
        cleaned_name = name.strip()
        if not cleaned_code:
            raise RuleValidationError("rule set code must be non-empty")
        if not cleaned_name:
            raise RuleValidationError("rule set name must be non-empty")
        norm_currency = validate_currency(currency)
        validated_rules = _validate_draft_rules(norm_currency, draft_rules)

        row = RuleSetModel(
            id=uuid.uuid4(),
            code=cleaned_code,
            name=cleaned_name,
            currency=norm_currency,
            draft_rules_json=validated_rules,
            draft_revision=1,
            next_version_number=1,
        )
        session.add(row)
        try:
            session.flush()
        except IntegrityError as exc:
            raise DraftRevisionConflictError(
                f"Rule set with code {cleaned_code!r} already exists"
            ) from exc
        return row

    def get_by_id(self, session: Session, rule_set_id: uuid.UUID) -> RuleSetModel:
        row = session.get(RuleSetModel, rule_set_id)
        if row is None:
            raise NotFoundError(f"RuleSet {rule_set_id} not found")
        return row

    def get_by_code(self, session: Session, code: str) -> RuleSetModel:
        cleaned = code.strip() if isinstance(code, str) else ""
        if not cleaned:
            raise RuleValidationError("rule_set_code must be a non-empty string")
        stmt = select(RuleSetModel).where(RuleSetModel.code == cleaned)
        row = session.scalar(stmt)
        if row is None:
            raise NotFoundError(f"RuleSet code={cleaned!r} not found")
        return row

    def update_draft(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        expected_revision: int,
        draft_rules: Sequence[dict[str, Any]],
        name: str | None = None,
    ) -> RuleSetModel:
        existing = self.get_by_id(session, rule_set_id)
        validated_rules = _validate_draft_rules(existing.currency, draft_rules)
        values: dict[str, Any] = {
            "draft_rules_json": validated_rules,
            "draft_revision": RuleSetModel.draft_revision + 1,
            "updated_at": text("clock_timestamp()"),
        }
        if name is not None:
            cleaned_name = name.strip()
            if not cleaned_name:
                raise RuleValidationError("rule set name must be non-empty")
            values["name"] = cleaned_name

        stmt = (
            update(RuleSetModel)
            .where(
                RuleSetModel.id == rule_set_id,
                RuleSetModel.draft_revision == expected_revision,
            )
            .values(**values)
            .returning(RuleSetModel)
        )
        updated = session.scalar(stmt)
        if updated is None:
            raise DraftRevisionConflictError(
                f"Draft revision mismatch for rule_set_id={rule_set_id} (expected {expected_revision})"
            )
        return updated

    def commit_version(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        created_by: str = "system",
        publish: bool = False,
    ) -> RuleSetVersionModel:
        rs = session.scalar(
            select(RuleSetModel)
            .where(RuleSetModel.id == rule_set_id)
            .with_for_update()
        )
        if rs is None:
            raise NotFoundError(f"RuleSet {rule_set_id} not found")

        version_number = rs.next_version_number
        snapshot = parse_rule_set_snapshot(
            {
                "version": version_number,
                "currency": rs.currency,
                "rules": list(rs.draft_rules_json),
            }
        )
        # Validate snapshot compiles cleanly into in-memory index before inserting
        CompiledRuleIndex.from_snapshot(snapshot)

        canonical_rules = [r.model_dump(mode="json") for r in snapshot.rules]
        digest = canonical_rules_sha256(version_number, rs.currency, canonical_rules)

        version_row = RuleSetVersionModel(
            id=uuid.uuid4(),
            rule_set_id=rs.id,
            version_number=version_number,
            currency=rs.currency,
            rules_json=canonical_rules,
            content_sha256=digest,
            created_by=created_by.strip() or "system",
        )
        session.add(version_row)
        rs.next_version_number = version_number + 1
        session.flush()

        if publish:
            self._upsert_activation(
                session,
                rule_set_id=rs.id,
                rule_set_code=rs.code,
                version_row=version_row,
                published_by=created_by.strip() or "system",
            )
        return version_row

    def publish_version(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        version_id: uuid.UUID,
        published_by: str = "system",
    ) -> RuleSetActivationModel:
        rs = session.scalar(
            select(RuleSetModel)
            .where(RuleSetModel.id == rule_set_id)
            .with_for_update()
        )
        if rs is None:
            raise NotFoundError(f"RuleSet {rule_set_id} not found")

        version_row, _snapshot = self.get_version(session, version_id=version_id, verify_hash=True)
        if version_row.rule_set_id != rule_set_id:
            raise NotFoundError(
                f"Version {version_id} does not belong to rule_set {rule_set_id}"
            )

        return self._upsert_activation(
            session,
            rule_set_id=rs.id,
            rule_set_code=rs.code,
            version_row=version_row,
            published_by=published_by.strip() or "system",
        )

    def _upsert_activation(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        rule_set_code: str,
        version_row: RuleSetVersionModel,
        published_by: str,
    ) -> RuleSetActivationModel:
        stmt = (
            pg_insert(RuleSetActivationModel)
            .values(
                rule_set_id=rule_set_id,
                active_version_id=version_row.id,
                active_version_number=version_row.version_number,
                published_by=published_by,
            )
            .on_conflict_do_update(
                index_elements=[RuleSetActivationModel.rule_set_id],
                set_={
                    "active_version_id": version_row.id,
                    "active_version_number": version_row.version_number,
                    "published_at": text("clock_timestamp()"),
                    "published_by": published_by,
                },
            )
            .returning(RuleSetActivationModel)
        )
        activation = session.scalar(stmt)
        assert activation is not None
        session.execute(
            text("SELECT pg_notify('promoforge_ruleset_published', :payload)"),
            {"payload": f"{rule_set_code}:{version_row.version_number}"},
        )
        return activation

    def get_version(
        self,
        session: Session,
        *,
        version_id: uuid.UUID,
        verify_hash: bool = True,
    ) -> tuple[RuleSetVersionModel, RuleSetSnapshot]:
        version_row = session.get(RuleSetVersionModel, version_id)
        if version_row is None:
            raise NotFoundError(f"RuleSetVersion {version_id} not found")

        snapshot = parse_rule_set_snapshot(
            {
                "version": version_row.version_number,
                "currency": version_row.currency,
                "rules": list(version_row.rules_json),
            }
        )
        if verify_hash:
            actual_sha = canonical_rules_sha256(
                version_row.version_number,
                version_row.currency,
                list(version_row.rules_json),
            )
            if actual_sha != version_row.content_sha256:
                raise SnapshotIntegrityError(
                    f"RuleSetVersion {version_row.id} content_sha256 mismatch"
                )
        return version_row, snapshot

    def get_activation(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
    ) -> RuleSetActivationModel | None:
        return session.get(RuleSetActivationModel, rule_set_id)

    def list_rule_sets(
        self,
        session: Session,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[tuple[RuleSetModel, RuleSetActivationModel | None]]]:
        if isinstance(limit, bool) or limit < 1 or limit > 200:
            raise RuleValidationError("limit must be between 1 and 200")
        if isinstance(offset, bool) or offset < 0:
            raise RuleValidationError("offset must be >= 0")

        total = int(session.scalar(select(func.count(RuleSetModel.id))) or 0)
        stmt = (
            select(RuleSetModel, RuleSetActivationModel)
            .outerjoin(
                RuleSetActivationModel,
                RuleSetActivationModel.rule_set_id == RuleSetModel.id,
            )
            .order_by(RuleSetModel.created_at.desc(), RuleSetModel.code.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = [(rs, act) for rs, act in session.execute(stmt).all()]
        return total, rows

    def list_versions(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[int, list[RuleSetVersionModel]]:
        if isinstance(limit, bool) or limit < 1 or limit > 200:
            raise RuleValidationError("limit must be between 1 and 200")
        if isinstance(offset, bool) or offset < 0:
            raise RuleValidationError("offset must be >= 0")

        self.get_by_id(session, rule_set_id)
        total = int(
            session.scalar(
                select(func.count(RuleSetVersionModel.id)).where(
                    RuleSetVersionModel.rule_set_id == rule_set_id
                )
            )
            or 0
        )
        rows = list(
            session.scalars(
                select(RuleSetVersionModel)
                .where(RuleSetVersionModel.rule_set_id == rule_set_id)
                .order_by(RuleSetVersionModel.version_number.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return total, rows

    def get_version_by_code_and_number(
        self,
        session: Session,
        *,
        code: str,
        version_number: int,
        verify_hash: bool = True,
    ) -> tuple[RuleSetModel, RuleSetVersionModel, RuleSetActivationModel | None, RuleSetSnapshot]:
        if isinstance(version_number, bool) or version_number < 1:
            raise RuleValidationError("version_number must be >= 1")
        rs_row = self.get_by_code(session, code)
        ver_row = session.scalar(
            select(RuleSetVersionModel).where(
                RuleSetVersionModel.rule_set_id == rs_row.id,
                RuleSetVersionModel.version_number == version_number,
            )
        )
        if ver_row is None:
            raise NotFoundError(
                f"Version {version_number} not found for rule_set code={rs_row.code!r}"
            )
        _, snapshot = self.get_version(
            session, version_id=ver_row.id, verify_hash=verify_hash
        )
        activation_row = self.get_activation(session, rule_set_id=rs_row.id)
        return rs_row, ver_row, activation_row, snapshot

    def list_active_rule_set_ids(self, session: Session) -> list[uuid.UUID]:
        stmt = select(RuleSetActivationModel.rule_set_id).order_by(
            RuleSetActivationModel.rule_set_id.asc()
        )
        return list(session.scalars(stmt).all())

    def _get_active_version_bundle(
        self,
        session: Session,
        where_clause: ColumnElement[bool],
        *,
        not_found_message: str,
        verify_hash: bool = True,
    ) -> tuple[RuleSetModel, RuleSetVersionModel, RuleSetActivationModel, RuleSetSnapshot]:
        stmt = (
            select(RuleSetModel, RuleSetVersionModel, RuleSetActivationModel)
            .join(
                RuleSetActivationModel,
                RuleSetActivationModel.rule_set_id == RuleSetModel.id,
            )
            .join(
                RuleSetVersionModel,
                RuleSetVersionModel.id == RuleSetActivationModel.active_version_id,
            )
            .where(where_clause)
        )
        result = session.execute(stmt).first()
        if result is None:
            raise NotFoundError(not_found_message)
        rs_row, version_row, activation_row = result
        _, snapshot = self.get_version(
            session, version_id=version_row.id, verify_hash=verify_hash
        )
        if (
            version_row.rule_set_id != rs_row.id
            or activation_row.rule_set_id != rs_row.id
            or activation_row.active_version_id != version_row.id
            or activation_row.active_version_number != version_row.version_number
        ):
            raise SnapshotIntegrityError(
                f"Active pointer mismatch for rule_set_id={rs_row.id}"
            )
        return rs_row, version_row, activation_row, snapshot

    def get_active_version_by_id(
        self,
        session: Session,
        *,
        rule_set_id: uuid.UUID,
        verify_hash: bool = True,
    ) -> tuple[RuleSetModel, RuleSetVersionModel, RuleSetActivationModel, RuleSetSnapshot]:
        return self._get_active_version_bundle(
            session,
            RuleSetModel.id == rule_set_id,
            not_found_message=f"No active published version for rule_set_id={rule_set_id}",
            verify_hash=verify_hash,
        )

    def get_active_version_by_code(
        self,
        session: Session,
        *,
        code: str = "default",
        verify_hash: bool = True,
    ) -> tuple[RuleSetModel, RuleSetVersionModel, RuleSetActivationModel, RuleSetSnapshot]:
        cleaned_code = code.strip() if isinstance(code, str) else ""
        if not cleaned_code:
            raise RuleValidationError("rule_set_code must be a non-empty string")
        return self._get_active_version_bundle(
            session,
            RuleSetModel.code == cleaned_code,
            not_found_message=f"No active published version for rule_set code={cleaned_code!r}",
            verify_hash=verify_hash,
        )

    def get_active_snapshot(
        self,
        session: Session,
        *,
        code: str = "default",
        verify_hash: bool = True,
    ) -> tuple[RuleSetModel, RuleSetVersionModel, CompiledRuleIndex]:
        rs_row, version_row, _activation, snapshot = self.get_active_version_by_code(
            session, code=code, verify_hash=verify_hash
        )
        return rs_row, version_row, CompiledRuleIndex.from_snapshot(snapshot)
