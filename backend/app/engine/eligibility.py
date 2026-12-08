"""Rule-level eligibility evaluation (active flag, UTC validity window, 30d limit, Nth visit)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from app.core.exceptions import CurrencyMismatchError
from app.domain.cart import Cart, CustomerContext
from app.domain.pricing import RejectionReason
from app.domain.promotions import (
    NthVisitRule,
    OrderSpendThresholdRule,
    PromotionRule,
)


def normalize_utc(dt: datetime) -> datetime:
    """Normalize a naive or timezone-aware datetime to UTC."""
    if dt.tzinfo is timezone.utc:
        return dt
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True, slots=True)
class EligibilityVerdict:
    """Result of evaluating rule-level eligibility preconditions."""

    eligible: bool
    rejection_reason: RejectionReason | None = None


def check_validity_window(
    rule: PromotionRule,
    evaluated_at: datetime,
) -> RejectionReason | None:
    """Check rule activation flag and inclusive [valid_from, valid_until] UTC window."""
    validity = rule.validity
    if not validity.active:
        return RejectionReason.INACTIVE

    if validity.valid_from is None and validity.valid_until is None:
        return None

    now_utc = normalize_utc(evaluated_at)
    if validity.valid_from is not None:
        if now_utc < normalize_utc(validity.valid_from):
            return RejectionReason.OUTSIDE_VALIDITY_WINDOW
    if validity.valid_until is not None:
        if now_utc > normalize_utc(validity.valid_until):
            return RejectionReason.OUTSIDE_VALIDITY_WINDOW
    return None


def classify_unindexed_rule(
    rule: PromotionRule,
    evaluated_at: datetime,
) -> RejectionReason:
    """Classify a rule skipped by target indexing for complete audit traces."""
    window_rejection = check_validity_window(rule, evaluated_at)
    if window_rejection is not None:
        return window_rejection
    return RejectionReason.NO_MATCHING_UNITS


def evaluate_rule_eligibility(
    rule: PromotionRule,
    cart: Cart,
    customer: CustomerContext,
    evaluated_at: datetime,
) -> EligibilityVerdict:
    """Evaluate all rule-level preconditions independent of unit selection."""
    if rule.currency != cart.currency:
        raise CurrencyMismatchError(
            f"Rule {rule.rule_id!r} currency {rule.currency} != cart currency {cart.currency}"
        )

    window_rejection = check_validity_window(rule, evaluated_at)
    if window_rejection is not None:
        return EligibilityVerdict(eligible=False, rejection_reason=window_rejection)

    if (
        rule.customer_eligibility.once_per_30_days
        and rule.rule_id in customer.redeemed_rule_ids_30d
    ):
        return EligibilityVerdict(
            eligible=False,
            rejection_reason=RejectionReason.ALREADY_REDEEMED_30D,
        )

    required_visit = (
        rule.nth_visit
        if isinstance(rule, NthVisitRule)
        else rule.customer_eligibility.nth_visit_in_month
    )
    if required_visit is not None and customer.monthly_visit_count != required_visit:
        return EligibilityVerdict(
            eligible=False,
            rejection_reason=RejectionReason.VISIT_MISMATCH,
        )

    if cart.total_units == 0:
        return EligibilityVerdict(
            eligible=False,
            rejection_reason=RejectionReason.NO_MATCHING_UNITS,
        )

    if (
        isinstance(rule, OrderSpendThresholdRule)
        and cart.subtotal_minor < rule.threshold_minor
    ):
        return EligibilityVerdict(
            eligible=False,
            rejection_reason=RejectionReason.BELOW_THRESHOLD,
        )

    return EligibilityVerdict(eligible=True)
