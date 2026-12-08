"""HTTP request and response schemas for rule sets, versions, and drafts."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)

from app.core.exceptions import MoneyError
from app.db.models import RuleSetActivationModel, RuleSetModel, RuleSetVersionModel
from app.domain.promotions import PromotionRule, parse_promotion_rule
from app.financial.money import validate_currency


def _clean_required_str(value: str, field_name: str, *, max_len: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    cleaned = value.strip()
    if max_len is not None and len(cleaned) > max_len:
        raise ValueError(f"{field_name} exceeds maximum length {max_len}")
    return cleaned


def _validate_rule_collection(
    currency: str, rules: tuple[PromotionRule, ...]
) -> tuple[PromotionRule, ...]:
    seen_ids: set[str] = set()
    for rule in rules:
        if rule.rule_id in seen_ids:
            raise ValueError(f"Duplicate rule_id in rules: {rule.rule_id!r}")
        seen_ids.add(rule.rule_id)
        if rule.currency != currency:
            raise ValueError(
                f"Rule {rule.rule_id!r} currency {rule.currency} does not match "
                f"rule set currency {currency}"
            )
    return rules


class RuleSetCreateRequest(BaseModel):
    """Request payload to create a new draft rule set."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    code: str
    name: str
    currency: str = "USD"
    draft_rules: tuple[PromotionRule, ...] = ()

    @field_validator("code")
    @classmethod
    def _check_code(cls, value: str) -> str:
        return _clean_required_str(value, "code", max_len=64)

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return _clean_required_str(value, "name", max_len=200)

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _check_rules(self) -> RuleSetCreateRequest:
        _validate_rule_collection(self.currency, self.draft_rules)
        return self


class RuleSetDraftUpdateRequest(BaseModel):
    """Optimistic-concurrency draft update payload."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    expected_revision: StrictInt = Field(ge=1)
    draft_rules: tuple[PromotionRule, ...]
    name: str | None = None

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_required_str(value, "name", max_len=200)

    @model_validator(mode="after")
    def _check_unique_rule_ids(self) -> RuleSetDraftUpdateRequest:
        seen: set[str] = set()
        for rule in self.draft_rules:
            if rule.rule_id in seen:
                raise ValueError(f"Duplicate rule_id in draft_rules: {rule.rule_id!r}")
            seen.add(rule.rule_id)
        return self


class ActiveVersionPointerResponse(BaseModel):
    """Metadata pointer to the currently active published rule-set version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    active_version_id: UUID
    active_version_number: StrictInt = Field(ge=1)
    published_at: datetime
    published_by: str

    @classmethod
    def from_model(
        cls, activation: RuleSetActivationModel
    ) -> ActiveVersionPointerResponse:
        return cls(
            active_version_id=activation.active_version_id,
            active_version_number=activation.active_version_number,
            published_at=activation.published_at,
            published_by=activation.published_by,
        )


class RuleSetDetailResponse(BaseModel):
    """Detailed rule-set response including current draft and active pointer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    code: str
    name: str
    currency: str
    draft_revision: StrictInt = Field(ge=1)
    next_version_number: StrictInt = Field(ge=1)
    draft_rules: tuple[PromotionRule, ...]
    active_version: ActiveVersionPointerResponse | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_models(
        cls,
        rule_set: RuleSetModel,
        activation: RuleSetActivationModel | None = None,
    ) -> RuleSetDetailResponse:
        parsed_rules = tuple(
            parse_promotion_rule(raw) for raw in rule_set.draft_rules_json
        )
        return cls(
            id=rule_set.id,
            code=rule_set.code,
            name=rule_set.name,
            currency=rule_set.currency,
            draft_revision=rule_set.draft_revision,
            next_version_number=rule_set.next_version_number,
            draft_rules=parsed_rules,
            active_version=(
                ActiveVersionPointerResponse.from_model(activation)
                if activation is not None
                else None
            ),
            created_at=rule_set.created_at,
            updated_at=rule_set.updated_at,
        )


class RuleSetPublishRequest(BaseModel):
    """Optional attribution payload when publishing an immutable version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    published_by: str = "system"
    version_id: UUID | None = None

    @field_validator("published_by")
    @classmethod
    def _check_published_by(cls, value: str) -> str:
        return _clean_required_str(value, "published_by", max_len=128)


class RuleSetPublishResponse(BaseModel):
    """Response confirming atomic creation & activation of a rule-set version."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_id: UUID
    rule_set_code: str
    version_id: UUID
    version_number: StrictInt = Field(ge=1)
    currency: str
    content_sha256: str
    published_at: datetime
    published_by: str

    @classmethod
    def from_models(
        cls,
        *,
        rule_set_code: str,
        version: RuleSetVersionModel,
        activation: RuleSetActivationModel,
    ) -> RuleSetPublishResponse:
        return cls(
            rule_set_id=version.rule_set_id,
            rule_set_code=rule_set_code,
            version_id=version.id,
            version_number=version.version_number,
            currency=version.currency,
            content_sha256=version.content_sha256,
            published_at=activation.published_at,
            published_by=activation.published_by,
        )


class RuleSetVersionSummaryResponse(BaseModel):
    """Immutable version metadata entry in version history listings."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID
    rule_set_id: UUID
    version_number: StrictInt = Field(ge=1)
    currency: str
    content_sha256: str
    created_by: str
    created_at: datetime

    @classmethod
    def from_model(
        cls, version: RuleSetVersionModel
    ) -> RuleSetVersionSummaryResponse:
        return cls(
            id=version.id,
            rule_set_id=version.rule_set_id,
            version_number=version.version_number,
            currency=version.currency,
            content_sha256=version.content_sha256,
            created_by=version.created_by,
            created_at=version.created_at,
        )


class RuleSetListResponse(BaseModel):
    """Paginated listing of rule sets with draft and active pointers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total: StrictInt = Field(ge=0)
    limit: StrictInt = Field(ge=1, le=200)
    offset: StrictInt = Field(ge=0)
    rule_sets: tuple[RuleSetDetailResponse, ...]


class RuleSetVersionDetailResponse(BaseModel):
    """Specific immutable historical rule-set version with validated rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_id: UUID
    rule_set_code: str
    version_id: UUID
    version_number: StrictInt = Field(ge=1)
    currency: str
    content_sha256: str
    rules: tuple[PromotionRule, ...]
    is_active: bool
    created_by: str
    created_at: datetime

    @classmethod
    def from_models(
        cls,
        *,
        rule_set_code: str,
        version: RuleSetVersionModel,
        activation: RuleSetActivationModel | None = None,
    ) -> RuleSetVersionDetailResponse:
        parsed_rules = tuple(parse_promotion_rule(raw) for raw in version.rules_json)
        return cls(
            rule_set_id=version.rule_set_id,
            rule_set_code=rule_set_code,
            version_id=version.id,
            version_number=version.version_number,
            currency=version.currency,
            content_sha256=version.content_sha256,
            rules=parsed_rules,
            is_active=(
                activation is not None and activation.active_version_id == version.id
            ),
            created_by=version.created_by,
            created_at=version.created_at,
        )


class RuleSetVersionHistoryResponse(BaseModel):
    """Paginated version history for a rule set."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_id: UUID
    rule_set_code: str
    total: StrictInt = Field(ge=0)
    limit: StrictInt = Field(ge=1, le=200)
    offset: StrictInt = Field(ge=0)
    versions: tuple[RuleSetVersionSummaryResponse, ...]


class ActiveRuleSetVersionResponse(BaseModel):
    """Active published rule-set version including canonical validated rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_id: UUID
    rule_set_code: str
    version_id: UUID
    version_number: StrictInt = Field(ge=1)
    currency: str
    content_sha256: str
    rules: tuple[PromotionRule, ...]
    published_at: datetime
    published_by: str
    created_at: datetime

    @classmethod
    def from_models(
        cls,
        *,
        rule_set_code: str,
        version: RuleSetVersionModel,
        activation: RuleSetActivationModel,
    ) -> ActiveRuleSetVersionResponse:
        parsed_rules = tuple(parse_promotion_rule(raw) for raw in version.rules_json)
        return cls(
            rule_set_id=version.rule_set_id,
            rule_set_code=rule_set_code,
            version_id=version.id,
            version_number=version.version_number,
            currency=version.currency,
            content_sha256=version.content_sha256,
            rules=parsed_rules,
            published_at=activation.published_at,
            published_by=activation.published_by,
            created_at=version.created_at,
        )


class RuleSetListResponse(BaseModel):
    """Paginated listing of rule sets with draft and active pointers."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total: StrictInt = Field(ge=0)
    limit: StrictInt = Field(ge=1, le=200)
    offset: StrictInt = Field(ge=0)
    rule_sets: tuple[RuleSetDetailResponse, ...]


class RuleSetVersionDetailResponse(BaseModel):
    """Specific immutable historical rule-set version with validated rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_set_id: UUID
    rule_set_code: str
    version_id: UUID
    version_number: StrictInt = Field(ge=1)
    currency: str
    content_sha256: str
    rules: tuple[PromotionRule, ...]
    is_active: bool
    created_by: str
    created_at: datetime

    @classmethod
    def from_models(
        cls,
        *,
        rule_set_code: str,
        version: RuleSetVersionModel,
        activation: RuleSetActivationModel | None = None,
    ) -> RuleSetVersionDetailResponse:
        parsed_rules = tuple(parse_promotion_rule(raw) for raw in version.rules_json)
        return cls(
            rule_set_id=version.rule_set_id,
            rule_set_code=rule_set_code,
            version_id=version.id,
            version_number=version.version_number,
            currency=version.currency,
            content_sha256=version.content_sha256,
            rules=parsed_rules,
            is_active=(
                activation is not None and activation.active_version_id == version.id
            ),
            created_by=version.created_by,
            created_at=version.created_at,
        )
