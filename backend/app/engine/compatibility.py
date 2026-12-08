"""Structural compatibility validation and BXGY tier-dependency invariants."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.pricing import RejectionReason
from app.engine.candidate_generator import PromotionCandidate


@dataclass(frozen=True, slots=True)
class CompatibilityVerdict:
    """Result of checking whether candidate(s) can coexist."""

    compatible: bool
    reason: str | None = None


def check_pairwise_compatibility(
    existing: PromotionCandidate,
    candidate: PromotionCandidate,
) -> CompatibilityVerdict:
    """Evaluate pairwise structural compatibility independent of discount order."""
    rule_a = existing.rule
    rule_b = candidate.rule

    if rule_a.rule_id != rule_b.rule_id:
        if (
            rule_a.exclusivity_group is not None
            and rule_a.exclusivity_group == rule_b.exclusivity_group
        ):
            return CompatibilityVerdict(
                compatible=False,
                reason=f"exclusive_with {rule_a.rule_id}",
            )

        overlap = (
            existing.applies_to_whole_order
            or candidate.applies_to_whole_order
            or ((existing.unit_mask & candidate.unit_mask) != 0)
        )
        if overlap and (not rule_a.stackable) and (not rule_b.stackable):
            return CompatibilityVerdict(
                compatible=False,
                reason=RejectionReason.UNIT_CONFLICT,
            )
        return CompatibilityVerdict(compatible=True)

    # Same rule_id checks
    if existing.scope == "order" or candidate.scope == "order":
        return CompatibilityVerdict(
            compatible=False,
            reason=RejectionReason.UNIT_CONFLICT,
        )
    if (existing.unit_mask & candidate.unit_mask) != 0:
        return CompatibilityVerdict(
            compatible=False,
            reason=RejectionReason.UNIT_CONFLICT,
        )
    if (
        existing.application_tier >= 1
        and existing.application_tier == candidate.application_tier
    ):
        return CompatibilityVerdict(
            compatible=False,
            reason=RejectionReason.UNIT_CONFLICT,
        )
    return CompatibilityVerdict(compatible=True)


def can_add_candidate(
    selected: Sequence[PromotionCandidate],
    candidate: PromotionCandidate,
) -> CompatibilityVerdict:
    """Check if ``candidate`` can be incrementally added to ``selected``."""
    same_rule_tiers: set[int] = set()
    same_rule_reward_mask = 0

    for existing in selected:
        verdict = check_pairwise_compatibility(existing, candidate)
        if not verdict.compatible:
            return verdict
        if existing.rule.rule_id == candidate.rule.rule_id:
            if existing.application_tier >= 1:
                same_rule_tiers.add(existing.application_tier)
                same_rule_reward_mask |= existing.reward_unit_mask

    if candidate.application_tier >= 1:
        for req_tier in candidate.required_prior_tiers:
            if req_tier not in same_rule_tiers:
                return CompatibilityVerdict(
                    compatible=False,
                    reason=RejectionReason.NOT_ELIGIBLE,
                )
        if (candidate.required_prior_reward_mask & ~same_rule_reward_mask) != 0:
            return CompatibilityVerdict(
                compatible=False,
                reason=RejectionReason.NOT_ELIGIBLE,
            )

    return CompatibilityVerdict(compatible=True)


def is_valid_candidate_set(candidates: Sequence[PromotionCandidate]) -> bool:
    """Order-independent O(S) compatibility oracle for any complete candidate subset."""
    non_stackable_unit_mask = 0
    has_non_stackable_order = False
    has_non_stackable_unit = False
    excl_winner: dict[str, str] = {}
    rule_unit_masks: dict[str, int] = {}
    order_rules: set[str] = set()
    by_rule_tiers: dict[str, list[PromotionCandidate]] = defaultdict(list)

    for cand in candidates:
        rule = cand.rule
        rid = rule.rule_id
        excl = rule.exclusivity_group
        if excl is not None:
            winner = excl_winner.get(excl)
            if winner is not None and winner != rid:
                return False
            excl_winner[excl] = rid

        if cand.scope == "order":
            if rid in order_rules:
                return False
            order_rules.add(rid)
            if not rule.stackable:
                if has_non_stackable_order or has_non_stackable_unit:
                    return False
                has_non_stackable_order = True
        else:
            prev_mask = rule_unit_masks.get(rid, 0)
            if (prev_mask & cand.unit_mask) != 0:
                return False
            rule_unit_masks[rid] = prev_mask | cand.unit_mask
            if not rule.stackable:
                if (
                    has_non_stackable_order
                    or (non_stackable_unit_mask & cand.unit_mask) != 0
                ):
                    return False
                has_non_stackable_unit = True
                non_stackable_unit_mask |= cand.unit_mask
            if cand.application_tier >= 1:
                by_rule_tiers[rid].append(cand)

    for rule_cands in by_rule_tiers.values():
        tiers = {c.application_tier for c in rule_cands}
        if len(tiers) != len(rule_cands):
            return False
        if tiers != set(range(1, len(rule_cands) + 1)):
            return False

        reward_mask = 0
        for c in rule_cands:
            reward_mask |= c.reward_unit_mask
        for c in rule_cands:
            if (c.required_prior_reward_mask & ~reward_mask) != 0:
                return False

    return True
