"""Deterministic promotion evaluation, pricing materialization, and trace generation."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from app.core.exceptions import PromoForgeError
from app.domain.cart import Cart, CustomerContext
from app.domain.pricing import (
    AppliedPromotion,
    LinePricingBreakdown,
    OptimizationMetadata,
    PricingQuoteResult,
    PricingTrace,
    RejectedPromotion,
    RejectionReason,
    UnitPricingAllocation,
)
from app.domain.promotions import (
    FixedReward,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    PercentageReward,
)
from app.engine.candidate_generator import (
    DEFAULT_MAX_CANDIDATES_PER_RULE,
    DEFAULT_MAX_TOTAL_CANDIDATES,
    PromotionCandidate,
    generate_candidates,
)
from app.engine.compatibility import is_valid_candidate_set
from app.engine.rule_index import CompiledRuleIndex
from app.financial.allocator import allocate_discount_minor
from app.financial.money import calculate_percentage_discount_minor


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    """Phase 2 evaluation output carrying completeness diagnostics."""

    quote: PricingQuoteResult
    is_search_space_complete: bool
    capped_rule_ids: tuple[str, ...]
    is_baseline_heuristic: bool = True


def materialize_pricing_result(
    cart: Cart,
    index: CompiledRuleIndex,
    selected_candidates: Sequence[PromotionCandidate],
    pre_rejected: Sequence[RejectedPromotion],
    *,
    optimization: OptimizationMetadata | None = None,
) -> PricingQuoteResult:
    """Materialize an exact conservation-checked PricingQuoteResult and trace.

    Shared by both Phase 2 baseline evaluation and Phase 3 optimal search.
    """
    if not is_valid_candidate_set(selected_candidates):
        raise PromoForgeError(
            "Cannot materialize pricing result from an incompatible candidate set"
        )

    num_units = cart.total_units
    unit_direct = [0] * num_units
    unit_order = [0] * num_units

    unit_non_stackable = sorted(
        (
            c
            for c in selected_candidates
            if c.scope in ("unit", "multi_unit") and not c.rule.stackable
        ),
        key=lambda c: (c.rule_order, c.candidate_id),
    )
    unit_stackable = sorted(
        (
            c
            for c in selected_candidates
            if c.scope in ("unit", "multi_unit") and c.rule.stackable
        ),
        key=lambda c: (c.rule_order, c.candidate_id),
    )
    order_cands = sorted(
        (c for c in selected_candidates if c.scope == "order"),
        key=lambda c: (c.rule_order, c.candidate_id),
    )

    applied_units_by_rule: dict[str, set[int]] = defaultdict(set)
    applied_saving_by_rule: dict[str, int] = defaultdict(int)
    rule_order_by_id: dict[str, int] = {
        r.rule_id: idx for idx, r in enumerate(index.rules_ordered)
    }
    post_rejections: dict[str, str] = {}

    # 1. Non-stackable unit / multi-unit promotions
    for cand in unit_non_stackable:
        cand_saving = 0
        for u_idx, disc in cand.unit_direct_discounts:
            remaining = cart.units[u_idx].unit_price_minor - unit_direct[u_idx]
            actual = min(disc, remaining)
            if actual > 0:
                unit_direct[u_idx] += actual
                cand_saving += actual
                applied_units_by_rule[cand.rule.rule_id].add(u_idx)
        if cand_saving > 0:
            applied_saving_by_rule[cand.rule.rule_id] += cand_saving

    # 2. Stackable unit / multi-unit promotions (evaluated on remaining payable price)
    for cand in unit_stackable:
        cand_saving = 0
        for u_idx, base_disc in cand.unit_direct_discounts:
            remaining = cart.units[u_idx].unit_price_minor - unit_direct[u_idx]
            if remaining <= 0:
                continue
            if isinstance(cand.rule, PercentageDiscountRule):
                actual = calculate_percentage_discount_minor(
                    remaining, cand.rule.percent_bps
                )
            else:
                actual = min(base_disc, remaining)
            if actual > 0:
                unit_direct[u_idx] += actual
                cand_saving += actual
                applied_units_by_rule[cand.rule.rule_id].add(u_idx)
        if cand_saving > 0:
            applied_saving_by_rule[cand.rule.rule_id] += cand_saving
        elif cand.rule.rule_id not in applied_saving_by_rule:
            post_rejections[cand.rule.rule_id] = RejectionReason.ZERO_SAVING

    # Precompute unit index ranges per line for fast order-level allocation
    line_unit_ranges: list[tuple[int, int]] = []
    cursor = 0
    for item in cart.items:
        line_unit_ranges.append((cursor, cursor + item.quantity))
        cursor += item.quantity

    # 3. Order-level promotions applied sequentially on remaining subtotal
    for cand in order_cands:
        remaining_subtotal = (
            cart.subtotal_minor - sum(unit_direct) - sum(unit_order)
        )
        if (
            isinstance(cand.rule, OrderSpendThresholdRule)
            and remaining_subtotal < cand.rule.threshold_minor
        ):
            post_rejections[cand.rule.rule_id] = RejectionReason.BELOW_THRESHOLD
            continue

        reward = cand.rule.reward
        if isinstance(reward, PercentageReward):
            order_saving = calculate_percentage_discount_minor(
                remaining_subtotal, reward.percent_bps
            )
        else:
            assert isinstance(reward, FixedReward)
            order_saving = min(reward.amount_minor, remaining_subtotal)

        if order_saving <= 0:
            post_rejections[cand.rule.rule_id] = RejectionReason.ZERO_SAVING
            continue

        line_weights = [
            item.line_subtotal_minor
            - sum(unit_direct[start:end])
            - sum(unit_order[start:end])
            for item, (start, end) in zip(cart.items, line_unit_ranges, strict=True)
        ]
        line_allocs = allocate_discount_minor(order_saving, line_weights)

        for (start, end), line_alloc in zip(
            line_unit_ranges, line_allocs, strict=True
        ):
            if line_alloc == 0:
                continue
            unit_weights = [
                cart.units[u_idx].unit_price_minor
                - unit_direct[u_idx]
                - unit_order[u_idx]
                for u_idx in range(start, end)
            ]
            u_allocs = allocate_discount_minor(line_alloc, unit_weights)
            for offset, u_alloc in enumerate(u_allocs):
                if u_alloc > 0:
                    u_idx = start + offset
                    unit_order[u_idx] += u_alloc
                    applied_units_by_rule[cand.rule.rule_id].add(u_idx)

        applied_saving_by_rule[cand.rule.rule_id] += order_saving

    # 4. Build line & unit breakdowns
    lines_breakdown: list[LinePricingBreakdown] = []
    for item, (start, end) in zip(cart.items, line_unit_ranges, strict=True):
        unit_allocs: list[UnitPricingAllocation] = []
        line_direct = 0
        line_order = 0
        for u_idx in range(start, end):
            unit = cart.units[u_idx]
            d_disc = unit_direct[u_idx]
            o_disc = unit_order[u_idx]
            t_disc = d_disc + o_disc
            line_direct += d_disc
            line_order += o_disc
            unit_allocs.append(
                UnitPricingAllocation(
                    unit_id=unit.unit_id,
                    line_id=item.line_id,
                    sku=item.sku,
                    original_minor=unit.unit_price_minor,
                    direct_discount_minor=d_disc,
                    allocated_order_discount_minor=o_disc,
                    total_discount_minor=t_disc,
                    paid_minor=unit.unit_price_minor - t_disc,
                )
            )
        line_total_disc = line_direct + line_order
        lines_breakdown.append(
            LinePricingBreakdown(
                line_id=item.line_id,
                sku=item.sku,
                quantity=item.quantity,
                unit_price_minor=item.unit_price_minor,
                original_minor=item.line_subtotal_minor,
                direct_discount_minor=line_direct,
                allocated_order_discount_minor=line_order,
                total_discount_minor=line_total_disc,
                final_minor=item.line_subtotal_minor - line_total_disc,
                unit_allocations=tuple(unit_allocs),
            )
        )

    # 5. Assemble deterministic trace (each rule in either applied or rejected)
    applied_entries = tuple(
        AppliedPromotion(
            rule=rule_id,
            units=tuple(
                cart.units[u_idx].unit_id
                for u_idx in sorted(applied_units_by_rule[rule_id])
            ),
            saving=saving,
        )
        for rule_id, saving in sorted(
            applied_saving_by_rule.items(),
            key=lambda kv: (rule_order_by_id[kv[0]], kv[0]),
        )
    )

    rejected_map: dict[str, RejectedPromotion] = {
        r.rule: r for r in pre_rejected if r.rule not in applied_saving_by_rule
    }
    for rule_id, reason in post_rejections.items():
        if rule_id not in applied_saving_by_rule and rule_id not in rejected_map:
            rejected_map[rule_id] = RejectedPromotion(rule=rule_id, reason=reason)

    rejected_entries = tuple(
        rejected_map[rule_id]
        for rule_id in sorted(
            rejected_map,
            key=lambda rid: (rule_order_by_id.get(rid, 10**9), rid),
        )
    )

    total_discount = sum(unit_direct) + sum(unit_order)
    return PricingQuoteResult(
        currency=cart.currency,
        rule_set_version=index.version,
        original_total_minor=cart.subtotal_minor,
        total_discount_minor=total_discount,
        final_total_minor=cart.subtotal_minor - total_discount,
        lines=tuple(lines_breakdown),
        trace=PricingTrace(
            applied=applied_entries,
            rejected=rejected_entries,
            version=index.version,
        ),
        optimization=optimization,
    )


def evaluate_baseline(
    cart: Cart,
    index: CompiledRuleIndex,
    customer: CustomerContext,
    evaluated_at: datetime,
    *,
    max_candidates_per_rule: int = DEFAULT_MAX_CANDIDATES_PER_RULE,
    max_total_candidates: int = DEFAULT_MAX_TOTAL_CANDIDATES,
) -> EvaluationResult:
    """Run deterministic Phase 2 baseline evaluation (NOT globally optimal).

    Selects conflict-free compatible candidates via a deterministic tier-aware
    greedy pass ordered by ``(-saving_minor, rule_order, application_tier, candidate_id)``.
    """
    if index.currency != cart.currency:
        from app.core.exceptions import CurrencyMismatchError

        raise CurrencyMismatchError(
            f"Rule set currency {index.currency} != cart currency {cart.currency}"
        )

    gen = generate_candidates(
        cart,
        index,
        customer,
        evaluated_at,
        max_candidates_per_rule=max_candidates_per_rule,
        max_total_candidates=max_total_candidates,
    )

    ordered_pool = sorted(
        gen.candidates,
        key=lambda c: (
            -c.saving_minor,
            c.rule_order,
            c.application_tier,
            c.candidate_id,
        ),
    )

    selected: list[PromotionCandidate] = []

    # Incremental O(1) compatibility state (semantics identical to can_add_candidate).
    non_stackable_unit_mask = 0
    has_non_stackable_order = False
    has_non_stackable_unit = False
    excl_winner: dict[str, str] = {}
    rule_unit_masks: dict[str, int] = defaultdict(int)
    selected_order_rules: set[str] = set()
    rule_tiers: dict[str, set[int]] = defaultdict(set)
    rule_reward_masks: dict[str, int] = defaultdict(int)

    def _fast_check(cand: PromotionCandidate) -> str | None:
        rule = cand.rule
        rid = rule.rule_id
        excl = rule.exclusivity_group
        if excl is not None:
            winner = excl_winner.get(excl)
            if winner is not None and winner != rid:
                return f"exclusive_with {winner}"

        if cand.scope == "order":
            if rid in selected_order_rules:
                return RejectionReason.UNIT_CONFLICT
            if not rule.stackable and (has_non_stackable_order or has_non_stackable_unit):
                return RejectionReason.UNIT_CONFLICT
            return None

        # Unit / multi-unit candidate
        if (rule_unit_masks.get(rid, 0) & cand.unit_mask) != 0:
            return RejectionReason.UNIT_CONFLICT
        if cand.application_tier >= 1 and cand.application_tier in rule_tiers.get(rid, ()):
            return RejectionReason.UNIT_CONFLICT
        if not rule.stackable:
            if has_non_stackable_order or (non_stackable_unit_mask & cand.unit_mask) != 0:
                return RejectionReason.UNIT_CONFLICT
        if cand.application_tier >= 1:
            tiers = rule_tiers.get(rid, ())
            for req_tier in cand.required_prior_tiers:
                if req_tier not in tiers:
                    return RejectionReason.NOT_ELIGIBLE
            if (cand.required_prior_reward_mask & ~rule_reward_masks.get(rid, 0)) != 0:
                return RejectionReason.NOT_ELIGIBLE
        return None

    def _accept(cand: PromotionCandidate) -> None:
        nonlocal non_stackable_unit_mask, has_non_stackable_order, has_non_stackable_unit
        rule = cand.rule
        rid = rule.rule_id
        selected.append(cand)
        if rule.exclusivity_group is not None:
            excl_winner.setdefault(rule.exclusivity_group, rid)
        if cand.scope == "order":
            selected_order_rules.add(rid)
            if not rule.stackable:
                has_non_stackable_order = True
        else:
            rule_unit_masks[rid] |= cand.unit_mask
            if not rule.stackable:
                has_non_stackable_unit = True
                non_stackable_unit_mask |= cand.unit_mask
            if cand.application_tier >= 1:
                rule_tiers[rid].add(cand.application_tier)
                rule_reward_masks[rid] |= cand.reward_unit_mask

    # Tier-aware pass: deferred higher-tier BXGY candidates only need rechecking when tiers advance.
    deferred_bxgy: list[PromotionCandidate] = []
    for cand in ordered_pool:
        reason = _fast_check(cand)
        if reason is None:
            _accept(cand)
        elif cand.application_tier >= 2 and reason == RejectionReason.NOT_ELIGIBLE:
            deferred_bxgy.append(cand)

    while deferred_bxgy:
        next_deferred: list[PromotionCandidate] = []
        progressed = False
        for cand in deferred_bxgy:
            reason = _fast_check(cand)
            if reason is None:
                _accept(cand)
                progressed = True
            elif reason == RejectionReason.NOT_ELIGIBLE:
                next_deferred.append(cand)
        if not progressed:
            break
        deferred_bxgy = next_deferred

    # Collect deterministic rejection reasons for any candidate rules that had 0 applied cands
    applied_rule_ids = {c.rule.rule_id for c in selected}
    conflict_rejections: list[RejectedPromotion] = list(gen.rejected_rules)
    seen_rejected = {r.rule for r in conflict_rejections}

    for cand in ordered_pool:
        rid = cand.rule.rule_id
        if rid in applied_rule_ids or rid in seen_rejected:
            continue
        reason = _fast_check(cand) or RejectionReason.UNIT_CONFLICT
        conflict_rejections.append(RejectedPromotion(rule=rid, reason=reason))
        seen_rejected.add(rid)

    quote = materialize_pricing_result(
        cart,
        index,
        selected,
        conflict_rejections,
        optimization=None,
    )
    return EvaluationResult(
        quote=quote,
        is_search_space_complete=gen.is_search_space_complete,
        capped_rule_ids=gen.capped_rule_ids,
        is_baseline_heuristic=True,
    )
