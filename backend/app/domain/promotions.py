"""JSON-serializable promotion rule schemas and rule-set snapshot models.

Schema validation is strictly decoupled from rule evaluation and optimization.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from app.core.exceptions import MoneyError, RuleValidationError
from app.financial.money import BPS_SCALE, validate_currency


def _clean_non_empty(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


def _clean_targets(targets: tuple[str, ...], field_name: str) -> tuple[str, ...]:
    if not targets:
        raise ValueError(f"{field_name} must contain at least one target")
    cleaned = tuple(_clean_non_empty(t, field_name) for t in targets)
    if len(set(cleaned)) != len(cleaned):
        raise ValueError(f"{field_name} must not contain duplicate targets")
    return cleaned


class CustomerEligibility(BaseModel):
    """Customer-level eligibility constraints (Aptos P3: Nth visit, once per 30 days)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    nth_visit_in_month: StrictInt | None = Field(default=None, ge=1)
    once_per_30_days: StrictBool = False


class ValidityWindow(BaseModel):
    """Activation and time-window validity constraints."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    active: StrictBool = True
    valid_from: datetime | None = None
    valid_until: datetime | None = None

    @model_validator(mode="after")
    def _check_window(self) -> ValidityWindow:
        if (
            self.valid_from is not None
            and self.valid_until is not None
            and self.valid_from > self.valid_until
        ):
            raise ValueError("valid_from must be <= valid_until")
        return self


class PercentageReward(BaseModel):
    """Order-level percentage discount reward in integer basis points."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["percentage"] = "percentage"
    percent_bps: StrictInt = Field(ge=1, le=BPS_SCALE)


class FixedReward(BaseModel):
    """Order-level fixed discount reward in integer minor units."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["fixed"] = "fixed"
    amount_minor: StrictInt = Field(ge=1)


OrderReward = Annotated[
    Union[PercentageReward, FixedReward],
    Field(discriminator="kind"),
]


class PromotionRuleBase(BaseModel):
    """Shared identity, stacking, priority, customer, and validity fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule_id: str
    name: str
    currency: str = "USD"
    priority: StrictInt = 0
    exclusivity_group: str | None = None
    stackable: StrictBool = False
    customer_eligibility: CustomerEligibility = Field(
        default_factory=CustomerEligibility
    )
    validity: ValidityWindow = Field(default_factory=ValidityWindow)

    @field_validator("rule_id", "name")
    @classmethod
    def _check_required_strings(cls, value: str, info: object) -> str:
        field_name = getattr(info, "field_name", "field")
        return _clean_non_empty(value, field_name)

    @field_validator("exclusivity_group")
    @classmethod
    def _check_exclusivity_group(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _clean_non_empty(value, "exclusivity_group")

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise ValueError(str(exc)) from exc


class PercentageDiscountRule(PromotionRuleBase):
    """Percentage discount on matching item SKUs or categories."""

    rule_type: Literal["percentage"] = "percentage"
    target_scope: Literal["item", "category"]
    targets: tuple[str, ...]
    percent_bps: StrictInt = Field(ge=1, le=BPS_SCALE)

    @field_validator("targets")
    @classmethod
    def _check_targets(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_targets(value, "targets")


class FixedDiscountRule(PromotionRuleBase):
    """Fixed minor-unit discount on matching item SKUs or categories."""

    rule_type: Literal["fixed"] = "fixed"
    target_scope: Literal["item", "category"]
    targets: tuple[str, ...]
    amount_minor: StrictInt = Field(ge=1)

    @field_validator("targets")
    @classmethod
    def _check_targets(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_targets(value, "targets")


class BuyXGetYRule(PromotionRuleBase):
    """Buy X eligible units, get Y cheapest eligible units free."""

    rule_type: Literal["buy_x_get_y"] = "buy_x_get_y"
    buy_scope: Literal["item", "category"]
    buy_targets: tuple[str, ...]
    buy_quantity: StrictInt = Field(ge=1)
    get_scope: Literal["item", "category"]
    get_targets: tuple[str, ...]
    get_quantity: StrictInt = Field(ge=1)

    @field_validator("buy_targets")
    @classmethod
    def _check_buy_targets(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_targets(value, "buy_targets")

    @field_validator("get_targets")
    @classmethod
    def _check_get_targets(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_targets(value, "get_targets")


class BundleComponent(BaseModel):
    """One required component of a bundle promotion."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    target_scope: Literal["item", "category"]
    target: str
    quantity: StrictInt = Field(ge=1)

    @field_validator("target")
    @classmethod
    def _check_target(cls, value: str) -> str:
        return _clean_non_empty(value, "target")


class BundlePriceRule(PromotionRuleBase):
    """Fixed total price when all specified bundle components are present."""

    rule_type: Literal["bundle_price"] = "bundle_price"
    components: tuple[BundleComponent, ...]
    bundle_price_minor: StrictInt = Field(ge=0)

    @field_validator("components")
    @classmethod
    def _check_components(
        cls, value: tuple[BundleComponent, ...]
    ) -> tuple[BundleComponent, ...]:
        if not value:
            raise ValueError("components must contain at least one BundleComponent")
        seen = [(c.target_scope, c.target) for c in value]
        if len(set(seen)) != len(seen):
            raise ValueError("components must not contain duplicate (scope, target)")
        return value


class OrderSpendThresholdRule(PromotionRuleBase):
    """Order-level discount triggered when eligible spend meets threshold."""

    rule_type: Literal["order_spend_threshold"] = "order_spend_threshold"
    threshold_minor: StrictInt = Field(ge=0)
    reward: OrderReward


class NthVisitRule(PromotionRuleBase):
    """Order-level reward applied on a customer's Nth visit in a month."""

    rule_type: Literal["nth_visit"] = "nth_visit"
    nth_visit: StrictInt = Field(ge=1)
    reward: OrderReward

    @model_validator(mode="after")
    def _sync_nth_visit_eligibility(self) -> NthVisitRule:
        if (
            self.customer_eligibility.nth_visit_in_month is not None
            and self.customer_eligibility.nth_visit_in_month != self.nth_visit
        ):
            raise ValueError(
                "customer_eligibility.nth_visit_in_month conflicts with nth_visit"
            )
        return self


PromotionRule = Annotated[
    Union[
        PercentageDiscountRule,
        FixedDiscountRule,
        BuyXGetYRule,
        BundlePriceRule,
        OrderSpendThresholdRule,
        NthVisitRule,
    ],
    Field(discriminator="rule_type"),
]

_PROMOTION_RULE_ADAPTER = TypeAdapter(PromotionRule)


class RuleSetSnapshot(BaseModel):
    """Immutable, versioned set of validated promotion rules."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: StrictInt = Field(ge=1)
    currency: str = "USD"
    rules: tuple[PromotionRule, ...] = ()

    @field_validator("currency")
    @classmethod
    def _check_currency(cls, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise ValueError(str(exc)) from exc

    @model_validator(mode="after")
    def _validate_rule_set_consistency(self) -> RuleSetSnapshot:
        seen_ids: set[str] = set()
        for rule in self.rules:
            if rule.rule_id in seen_ids:
                raise ValueError(f"Duplicate rule_id in rule set: {rule.rule_id!r}")
            seen_ids.add(rule.rule_id)
            if rule.currency != self.currency:
                raise ValueError(
                    f"Rule {rule.rule_id!r} currency {rule.currency} does not match "
                    f"rule set currency {self.currency}"
                )
        return self


def parse_promotion_rule(payload: dict[str, Any]) -> PromotionRule:
    """Parse and validate a single JSON promotion rule."""
    try:
        return _PROMOTION_RULE_ADAPTER.validate_python(payload)
    except ValidationError as exc:
        raise RuleValidationError(str(exc)) from exc


def parse_rule_set_snapshot(payload: dict[str, Any]) -> RuleSetSnapshot:
    """Parse and validate a versioned JSON rule-set snapshot."""
    try:
        return RuleSetSnapshot.model_validate(payload)
    except ValidationError as exc:
        raise RuleValidationError(str(exc)) from exc
