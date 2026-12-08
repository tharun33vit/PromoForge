"""Independent exhaustive 2^|C| reference solver for small promotion carts.

CRITICAL ISOLATION INVARIANT:
This module MUST NEVER import search_state, lower_bound, optimizer,
compatibility, or evaluator from app.engine. It re-implements subset
enumeration, constraint checking, and exact integer minor-unit payable
evaluation directly from domain definitions so differential tests genuinely
validate the production engine against an independent oracle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from app.domain.cart import Cart
from app.domain.promotions import (
    BuyXGetYRule,
    FixedReward,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    PercentageReward,
)
from app.financial.money import calculate_percentage_discount_minor

ScoreKey = tuple[int, tuple[tuple[int, str, int, tuple[int, ...], tuple[int, ...]], ...]]


@dataclass(frozen=True, slots=True)
class BruteForceResult:
    """Result from exhaustive subset enumeration over candidate promotions."""

    best_payable_minor: int
    best_candidates: tuple[Any, ...]
    score_key: ScoreKey
    subsets_checked: int
    valid_subsets_count: int


def canonical_candidate_sort_key(
    candidate: Any,
) -> tuple[int, str, int, tuple[int, ...], tuple[int, ...]]:
    """Canonical deterministic key matching the Phase 3 optimality specification."""
    return (
        -candidate.rule.priority,
        candidate.rule.rule_id,
        candidate.application_tier,
        candidate.unit_indices,
        candidate.reward_unit_indices,
    )


def compute_score_key(payable_minor: int, candidates: Sequence[Any]) -> ScoreKey:
    """Compute exact lexicographic score key (lower wins)."""
    canonical = sorted(candidates, key=canonical_candidate_sort_key)
    return (
        payable_minor,
        tuple(canonical_candidate_sort_key(c) for c in canonical),
    )


def is_independent_valid_subset(subset: Sequence[Any]) -> bool:
    """Verify full PromoForge compatibility without importing app.engine.compatibility."""
    if not subset:
        return True

    ns_unit_mask = 0
    has_ns_unit = False
    ns_order_count = 0

    excl_to_rule: dict[str, str] = {}
    rule_unit_masks: dict[str, int] = {}
    order_rules_seen: set[str] = set()
    bxgy_by_rule: dict[str, list[Any]] = {}

    for cand in subset:
        rule = cand.rule
        rid = rule.rule_id

        # 1. Exclusivity group: distinct rule_ids cannot share a non-None exclusivity group.
        excl = rule.exclusivity_group
        if excl is not None:
            owner = excl_to_rule.get(excl)
            if owner is not None and owner != rid:
                return False
            excl_to_rule[excl] = rid

        # 2. Scope & stacking rules.
        if cand.scope == "order":
            if rid in order_rules_seen:
                return False
            order_rules_seen.add(rid)
            if not rule.stackable:
                ns_order_count += 1
                if ns_order_count > 1:
                    return False
        else:
            # Non-order candidate (unit / multi_unit)
            if not rule.stackable:
                has_ns_unit = True
                if (ns_unit_mask & cand.unit_mask) != 0:
                    return False
                ns_unit_mask |= cand.unit_mask

            # Same rule_id cannot reuse any unit across multiple selected applications.
            prev_mask = rule_unit_masks.get(rid, 0)
            if (prev_mask & cand.unit_mask) != 0:
                return False
            rule_unit_masks[rid] = prev_mask | cand.unit_mask

            if isinstance(rule, BuyXGetYRule):
                bxgy_by_rule.setdefault(rid, []).append(cand)

    # Non-stackable order rules conflict with all non-stackable unit/multi-unit rules.
    if ns_order_count > 0 and has_ns_unit:
        return False

    # 3. BXGY explicit tier dependencies and strictly-cheaper reward prerequisites.
    for _rid, tiers in bxgy_by_rule.items():
        tiers_sorted = sorted(tiers, key=lambda c: c.application_tier)
        expected_tier = 1
        accumulated_reward_mask = 0
        for cand in tiers_sorted:
            if cand.application_tier != expected_tier:
                return False
            req_tiers = cand.required_prior_tiers
            if req_tiers != tuple(range(1, expected_tier)):
                return False
            if (
                accumulated_reward_mask & cand.required_prior_reward_mask
            ) != cand.required_prior_reward_mask:
                return False
            accumulated_reward_mask |= cand.reward_unit_mask
            expected_tier += 1

    return True


def evaluate_subset_payable(cart: Cart, subset: Sequence[Any]) -> int | None:
    """Independently compute final payable minor units, or None if any rule fails dynamically.

    A subset with zero-saving or below-threshold rules is rejected here because
    the strictly smaller subset without the ineffective rule is strictly better
    under canonical tie-breaking and avoids false applied promotions.
    """
    unit_rem = [u.unit_price_minor for u in cart.units]

    ns_units: list[Any] = []
    st_units: list[Any] = []
    order_cands: list[Any] = []

    for cand in subset:
        if cand.scope == "order":
            order_cands.append(cand)
        elif not cand.rule.stackable:
            ns_units.append(cand)
        else:
            st_units.append(cand)

    ns_units.sort(key=canonical_candidate_sort_key)
    st_units.sort(key=canonical_candidate_sort_key)
    order_cands.sort(key=canonical_candidate_sort_key)

    # Phase A: Non-stackable unit/multi-unit promotions (disjoint units, run on original prices).
    for cand in ns_units:
        cand_saving = 0
        if isinstance(cand.rule, PercentageDiscountRule):
            for u_idx in cand.unit_indices:
                disc = calculate_percentage_discount_minor(
                    unit_rem[u_idx], cand.rule.percent_bps
                )
                unit_rem[u_idx] -= disc
                cand_saving += disc
        else:
            for u_idx, planned in cand.unit_direct_discounts:
                disc = min(unit_rem[u_idx], planned)
                unit_rem[u_idx] -= disc
                cand_saving += disc
        if cand_saving <= 0:
            return None

    # Phase B: Stackable unit/multi-unit promotions (run in rule priority order on unit_rem).
    for cand in st_units:
        cand_saving = 0
        if isinstance(cand.rule, PercentageDiscountRule):
            for u_idx in cand.unit_indices:
                disc = calculate_percentage_discount_minor(
                    unit_rem[u_idx], cand.rule.percent_bps
                )
                unit_rem[u_idx] -= disc
                cand_saving += disc
        else:
            for u_idx, planned in cand.unit_direct_discounts:
                disc = min(unit_rem[u_idx], planned)
                unit_rem[u_idx] -= disc
                cand_saving += disc
        if cand_saving <= 0:
            return None

    # Phase C: Order-level promotions (run in rule priority order on post-unit rem_subtotal).
    rem_subtotal = sum(unit_rem)
    for cand in order_cands:
        rule = cand.rule
        if isinstance(rule, OrderSpendThresholdRule) and rem_subtotal < rule.threshold_minor:
            return None
        reward = rule.reward
        if isinstance(reward, FixedReward):
            disc = min(rem_subtotal, reward.amount_minor)
        elif isinstance(reward, PercentageReward):
            disc = calculate_percentage_discount_minor(rem_subtotal, reward.percent_bps)
        else:  # pragma: no cover - defensive exhaustive check
            raise TypeError(f"Unsupported order reward type: {type(reward).__name__}")
        if disc <= 0:
            return None
        rem_subtotal -= disc

    return rem_subtotal


def brute_force_solve(
    cart: Cart,
    candidates: Sequence[Any],
    *,
    max_candidates: int = 14,
) -> BruteForceResult:
    """Exhaustively enumerate all 2^|C| subsets and return the exact global optimum."""
    n = len(candidates)
    if n > max_candidates:
        raise ValueError(
            f"Brute-force solver capped at {max_candidates} candidates; received {n}"
        )

    best_payable = cart.subtotal_minor
    best_subset: tuple[Any, ...] = ()
    best_score = compute_score_key(best_payable, ())

    subsets_checked = 0
    valid_subsets = 0

    for mask in range(1 << n):
        subsets_checked += 1
        subset = [candidates[i] for i in range(n) if (mask & (1 << i)) != 0]
        if not is_independent_valid_subset(subset):
            continue
        payable = evaluate_subset_payable(cart, subset)
        if payable is None:
            continue
        valid_subsets += 1
        score = compute_score_key(payable, subset)
        if score < best_score:
            best_score = score
            best_payable = payable
            best_subset = tuple(sorted(subset, key=canonical_candidate_sort_key))

    return BruteForceResult(
        best_payable_minor=best_payable,
        best_candidates=best_subset,
        score_key=best_score,
        subsets_checked=subsets_checked,
        valid_subsets_count=valid_subsets,
    )
