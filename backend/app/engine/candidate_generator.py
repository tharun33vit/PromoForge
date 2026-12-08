"""Unit-level candidate generation and BXGY feasibility algorithms (Phase 2)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations, product
import time
from typing import Literal

from app.domain.cart import Cart, CartUnit, CustomerContext
from app.domain.pricing import RejectedPromotion, RejectionReason
from app.domain.promotions import (
    BundleComponent,
    BundlePriceRule,
    BuyXGetYRule,
    FixedDiscountRule,
    FixedReward,
    NthVisitRule,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    PercentageReward,
    PromotionRule,
)
from app.engine.eligibility import classify_unindexed_rule, evaluate_rule_eligibility
from app.engine.rule_index import CompiledRuleIndex
from app.financial.allocator import allocate_discount_minor
from app.financial.money import calculate_percentage_discount_minor

DEFAULT_MAX_CANDIDATES_PER_RULE = 1024
DEFAULT_MAX_TOTAL_CANDIDATES = 4096


@dataclass(frozen=True, slots=True)
class PromotionCandidate:
    """A concrete, immutable candidate application of a promotion rule."""

    candidate_id: str
    rule_order: int
    rule: PromotionRule
    scope: Literal["unit", "multi_unit", "order"]
    unit_indices: tuple[int, ...]
    unit_mask: int
    applies_to_whole_order: bool
    unit_direct_discounts: tuple[tuple[int, int], ...]
    saving_minor: int
    application_tier: int = 0
    required_prior_tiers: tuple[int, ...] = ()
    buy_unit_indices: tuple[int, ...] = ()
    reward_unit_indices: tuple[int, ...] = ()
    reward_unit_mask: int = 0
    required_prior_reward_mask: int = 0


@dataclass(frozen=True, slots=True)
class CandidateGenerationResult:
    """Output of rule indexing, eligibility filtering, and candidate streaming."""

    candidates: tuple[PromotionCandidate, ...]
    rejected_rules: tuple[RejectedPromotion, ...]
    is_search_space_complete: bool
    capped_rule_ids: tuple[str, ...]
    total_candidates_generated: int


def _unit_matches_target(
    unit: CartUnit, scope: Literal["item", "category"], targets: tuple[str, ...]
) -> bool:
    if scope == "item":
        return unit.sku in targets
    return unit.category in targets


def _bitmask_from_indices(indices: tuple[int, ...] | list[int] | set[int]) -> int:
    mask = 0
    for idx in indices:
        mask |= 1 << idx
    return mask


def compute_max_bxgy_applications(
    units: tuple[CartUnit, ...],
    buy_pool: tuple[int, ...],
    get_pool: tuple[int, ...],
    buy_quantity: int,
    get_quantity: int,
) -> int:
    """Compute exact maximum feasible simultaneous BXGY applications (K_feasible).

    Uses the proven G_only-first witness construction over sorted get_pool prices.
    This integer bound is used strictly to determine the number of tiers m = 1..K_feasible
    and never prunes equal-price reward alternatives during candidate generation.
    """
    if (
        len(buy_pool) < buy_quantity
        or len(get_pool) < get_quantity
        or buy_quantity <= 0
        or get_quantity <= 0
    ):
        return 0

    buy_set = set(buy_pool)
    get_set = set(get_pool)
    union_count = len(buy_set | get_set)
    k_upper = min(
        len(buy_pool) // buy_quantity,
        len(get_pool) // get_quantity,
        union_count // (buy_quantity + get_quantity),
    )
    if k_upper == 0:
        return 0

    b_only_count = len(buy_set - get_set)
    shared_set = buy_set & get_set
    g_only_set = get_set - buy_set

    sorted_get = sorted(
        get_pool, key=lambda idx: (units[idx].unit_price_minor, idx)
    )

    k_feasible = 0
    for m in range(1, k_upper + 1):
        rewards_needed = m * get_quantity
        p_cut = units[sorted_get[rewards_needed - 1]].unit_price_minor

        mandatory_count = 0
        mandatory_shared = 0
        tie_g_only_count = 0
        tie_shared_count = 0

        for idx in sorted_get:
            price = units[idx].unit_price_minor
            if price < p_cut:
                mandatory_count += 1
                if idx in shared_set:
                    mandatory_shared += 1
            elif price == p_cut:
                if idx in g_only_set:
                    tie_g_only_count += 1
                else:
                    tie_shared_count += 1
            else:
                break

        tie_needed = rewards_needed - mandatory_count
        # G_only-first witness minimizes consumption of shared-pool units at p_cut.
        tie_shared_used = max(0, tie_needed - tie_g_only_count)
        if tie_shared_used > tie_shared_count:
            break

        shared_used_in_g = mandatory_shared + tie_shared_used
        available_buy = b_only_count + (len(shared_set) - shared_used_in_g)
        if available_buy >= m * buy_quantity:
            k_feasible = m
        else:
            break

    return k_feasible


def _iter_tier_reward_groups(
    units: tuple[CartUnit, ...],
    sorted_get: list[int],
    tier: int,
    get_quantity: int,
) -> Iterator[tuple[int, ...]]:
    """Yield every Y-subset G of get_pool whose sorted prices equal slot_prices_m."""
    start = (tier - 1) * get_quantity
    end = tier * get_quantity
    slot_prices = tuple(units[idx].unit_price_minor for idx in sorted_get[start:end])
    price_counts = Counter(slot_prices)

    by_price: dict[int, list[int]] = {}
    for idx in sorted_get:
        p = units[idx].unit_price_minor
        if p in price_counts:
            by_price.setdefault(p, []).append(idx)

    per_price_iterables = [
        combinations(by_price[price], count)
        for price, count in sorted(price_counts.items())
    ]
    for group_parts in product(*per_price_iterables):
        merged = tuple(sorted(idx for part in group_parts for idx in part))
        yield merged


def _collect_matching_indices(
    targets: tuple[str, ...],
    scope: Literal["item", "category"],
    units_by_sku: dict[str, list[int]],
    units_by_category: dict[str, list[int]],
) -> tuple[int, ...]:
    bucket = units_by_sku if scope == "item" else units_by_category
    if len(targets) == 1:
        return tuple(bucket.get(targets[0], ()))
    matched: list[int] = []
    for target in targets:
        matched.extend(bucket.get(target, ()))
    matched.sort()
    return tuple(matched)


def _stream_bxgy_candidates(
    rule: BuyXGetYRule,
    rule_order: int,
    units: tuple[CartUnit, ...],
    units_by_sku: dict[str, list[int]],
    units_by_category: dict[str, list[int]],
) -> tuple[Iterator[PromotionCandidate], bool]:
    """Build a lazy stream of valid BXGY candidates across tiers 1..K_feasible.

    Returns ``(iterator, had_eligible_pools)``.
    """
    buy_pool = _collect_matching_indices(
        rule.buy_targets, rule.buy_scope, units_by_sku, units_by_category
    )
    get_pool = _collect_matching_indices(
        rule.get_targets, rule.get_scope, units_by_sku, units_by_category
    )
    k_feasible = compute_max_bxgy_applications(
        units, buy_pool, get_pool, rule.buy_quantity, rule.get_quantity
    )
    if k_feasible == 0:
        return iter(()), False

    sorted_get = sorted(
        get_pool, key=lambda idx: (units[idx].unit_price_minor, idx)
    )
    get_set = set(get_pool)

    def _generator() -> Iterator[PromotionCandidate]:
        seq = 0
        for tier in range(1, k_feasible + 1):
            prior_tiers = tuple(range(1, tier))
            for reward_units in _iter_tier_reward_groups(
                units, sorted_get, tier, rule.get_quantity
            ):
                saving = sum(units[g].unit_price_minor for g in reward_units)
                if saving <= 0:
                    continue

                reward_set = set(reward_units)
                max_g_price = max(units[g].unit_price_minor for g in reward_units)

                # Overlapping-pool cheapest-free invariant:
                # only buy units that are ALSO get-eligible must satisfy price(b) >= max(price(G)).
                valid_buy = [
                    b
                    for b in buy_pool
                    if b not in reward_set
                    and (b not in get_set or units[b].unit_price_minor >= max_g_price)
                ]
                if len(valid_buy) < rule.buy_quantity:
                    continue

                # Require strictly cheaper units in get_pool \ G to be claimed by same rule.
                prior_reward_indices = [
                    u_idx
                    for u_idx in get_pool
                    if u_idx not in reward_set
                    and units[u_idx].unit_price_minor < max_g_price
                ]
                required_prior_reward_mask = _bitmask_from_indices(prior_reward_indices)
                reward_mask = _bitmask_from_indices(reward_units)
                direct_discounts = tuple(
                    (g, units[g].unit_price_minor) for g in reward_units
                )

                for buy_units in combinations(valid_buy, rule.buy_quantity):
                    seq += 1
                    all_units = tuple(sorted(buy_units + reward_units))
                    yield PromotionCandidate(
                        candidate_id=f"{rule.rule_id}#t{tier}#c{seq}",
                        rule_order=rule_order,
                        rule=rule,
                        scope="multi_unit",
                        unit_indices=all_units,
                        unit_mask=_bitmask_from_indices(all_units),
                        applies_to_whole_order=False,
                        unit_direct_discounts=direct_discounts,
                        saving_minor=saving,
                        application_tier=tier,
                        required_prior_tiers=prior_tiers,
                        buy_unit_indices=buy_units,
                        reward_unit_indices=reward_units,
                        reward_unit_mask=reward_mask,
                        required_prior_reward_mask=required_prior_reward_mask,
                    )

    return _generator(), True


def _stream_bundle_candidates(
    rule: BundlePriceRule,
    rule_order: int,
    units: tuple[CartUnit, ...],
    units_by_sku: dict[str, list[int]],
    units_by_category: dict[str, list[int]],
) -> tuple[Iterator[PromotionCandidate], bool]:
    """Build a lazy stream of distinct positive-saving bundle candidates."""
    ordered_components: list[BundleComponent] = sorted(
        rule.components,
        key=lambda c: (0 if c.target_scope == "item" else 1, c.target, c.quantity),
    )
    pools: list[tuple[int, ...]] = []
    for comp in ordered_components:
        bucket = units_by_sku if comp.target_scope == "item" else units_by_category
        matching = tuple(bucket.get(comp.target, ()))
        if len(matching) < comp.quantity:
            return iter(()), False
        pools.append(matching)

    def _backtrack(comp_idx: int, used: set[int]) -> Iterator[tuple[int, ...]]:
        if comp_idx == len(ordered_components):
            yield tuple(sorted(used))
            return
        comp = ordered_components[comp_idx]
        available = [idx for idx in pools[comp_idx] if idx not in used]
        if len(available) < comp.quantity:
            return
        for chosen in combinations(available, comp.quantity):
            used.update(chosen)
            yield from _backtrack(comp_idx + 1, used)
            used.difference_update(chosen)

    def _generator() -> Iterator[PromotionCandidate]:
        seen_unit_tuples: set[tuple[int, ...]] = set()
        seq = 0
        for unit_tuple in _backtrack(0, set()):
            if unit_tuple in seen_unit_tuples:
                continue
            seen_unit_tuples.add(unit_tuple)

            unit_prices = [units[idx].unit_price_minor for idx in unit_tuple]
            gross_minor = sum(unit_prices)
            saving_minor = gross_minor - rule.bundle_price_minor
            if saving_minor <= 0:
                continue

            allocs = allocate_discount_minor(saving_minor, unit_prices)
            direct_discounts = tuple(
                zip(unit_tuple, allocs, strict=True)
            )
            seq += 1
            yield PromotionCandidate(
                candidate_id=f"{rule.rule_id}#c{seq}",
                rule_order=rule_order,
                rule=rule,
                scope="multi_unit",
                unit_indices=unit_tuple,
                unit_mask=_bitmask_from_indices(unit_tuple),
                applies_to_whole_order=False,
                unit_direct_discounts=direct_discounts,
                saving_minor=saving_minor,
            )

    return _generator(), True


def _stream_unit_rule_candidates(
    rule: PercentageDiscountRule | FixedDiscountRule,
    rule_order: int,
    units: tuple[CartUnit, ...],
    units_by_sku: dict[str, list[int]],
    units_by_category: dict[str, list[int]],
) -> tuple[Iterator[PromotionCandidate], bool]:
    """Stream 1 atomic candidate per matching CartUnit with positive saving."""
    matched_indices = _collect_matching_indices(
        rule.targets, rule.target_scope, units_by_sku, units_by_category
    )
    if not matched_indices:
        return iter(()), False

    def _generator() -> Iterator[PromotionCandidate]:
        seq = 0
        for u_idx in matched_indices:
            unit = units[u_idx]
            if isinstance(rule, PercentageDiscountRule):
                saving = calculate_percentage_discount_minor(
                    unit.unit_price_minor, rule.percent_bps
                )
            else:
                saving = min(rule.amount_minor, unit.unit_price_minor)
            if saving <= 0:
                continue
            seq += 1
            yield PromotionCandidate(
                candidate_id=f"{rule.rule_id}#c{seq}",
                rule_order=rule_order,
                rule=rule,
                scope="unit",
                unit_indices=(unit.unit_index,),
                unit_mask=1 << unit.unit_index,
                applies_to_whole_order=False,
                unit_direct_discounts=((unit.unit_index, saving),),
                saving_minor=saving,
            )

    return _generator(), True


def _stream_order_rule_candidate(
    rule: OrderSpendThresholdRule | NthVisitRule,
    rule_order: int,
    cart: Cart,
) -> tuple[Iterator[PromotionCandidate], bool]:
    """Generate a single order-level candidate evaluated on raw cart subtotal."""
    subtotal = cart.subtotal_minor
    reward = rule.reward
    if isinstance(reward, PercentageReward):
        saving = calculate_percentage_discount_minor(subtotal, reward.percent_bps)
    else:
        assert isinstance(reward, FixedReward)
        saving = min(reward.amount_minor, subtotal)

    if saving <= 0:
        return iter(()), True

    cand = PromotionCandidate(
        candidate_id=f"{rule.rule_id}#c1",
        rule_order=rule_order,
        rule=rule,
        scope="order",
        unit_indices=(),
        unit_mask=0,
        applies_to_whole_order=True,
        unit_direct_discounts=(),
        saving_minor=saving,
    )
    return iter((cand,)), True


def generate_candidates(
    cart: Cart,
    index: CompiledRuleIndex,
    customer: CustomerContext,
    evaluated_at: datetime,
    *,
    max_candidates_per_rule: int = DEFAULT_MAX_CANDIDATES_PER_RULE,
    max_total_candidates: int = DEFAULT_MAX_TOTAL_CANDIDATES,
    deadline_perf: float | None = None,
) -> CandidateGenerationResult:
    """Evaluate rule eligibility and stream bounded candidates for all relevant rules."""
    if max_candidates_per_rule <= 0 or max_total_candidates <= 0:
        raise ValueError("Candidate caps must be positive integers")

    units = cart.units
    units_by_sku: dict[str, list[int]] = {}
    units_by_category: dict[str, list[int]] = {}
    for unit in units:
        units_by_sku.setdefault(unit.sku, []).append(unit.unit_index)
        units_by_category.setdefault(unit.category, []).append(unit.unit_index)

    relevant_orders = set(index.retrieve_relevant_rule_orders(cart))
    all_candidates: list[PromotionCandidate] = []
    rejected_rules: list[RejectedPromotion] = []
    capped_rule_ids: list[str] = []
    is_complete = True

    def _reject_unprocessed_rules(start_order: int) -> None:
        for rem_idx in range(start_order, len(rules_ordered)):
            rem_rule = rules_ordered[rem_idx]
            if rem_idx not in relevant_orders:
                rejected_rules.append(
                    RejectedPromotion(
                        rule=rem_rule.rule_id,
                        reason=classify_unindexed_rule(rem_rule, evaluated_at),
                    )
                )
            else:
                verdict = evaluate_rule_eligibility(rem_rule, cart, customer, evaluated_at)
                rejected_rules.append(
                    RejectedPromotion(
                        rule=rem_rule.rule_id,
                        reason=(
                            verdict.rejection_reason
                            if not verdict.eligible and verdict.rejection_reason is not None
                            else RejectionReason.BUDGET_EXHAUSTED
                        ),
                    )
                )

    rules_ordered = index.rules_ordered
    for rule_order, rule in enumerate(rules_ordered):
        if (
            deadline_perf is not None
            and (rule_order & 15) == 15
            and time.perf_counter() >= deadline_perf
        ):
            is_complete = False
            _reject_unprocessed_rules(rule_order)
            break
        if rule_order not in relevant_orders:
            rejected_rules.append(
                RejectedPromotion(
                    rule=rule.rule_id,
                    reason=classify_unindexed_rule(rule, evaluated_at),
                )
            )
            continue

        verdict = evaluate_rule_eligibility(rule, cart, customer, evaluated_at)
        if not verdict.eligible:
            assert verdict.rejection_reason is not None
            rejected_rules.append(
                RejectedPromotion(rule=rule.rule_id, reason=verdict.rejection_reason)
            )
            continue

        if isinstance(rule, (PercentageDiscountRule, FixedDiscountRule)):
            stream, had_match = _stream_unit_rule_candidates(
                rule, rule_order, units, units_by_sku, units_by_category
            )
        elif isinstance(rule, BuyXGetYRule):
            stream, had_match = _stream_bxgy_candidates(
                rule, rule_order, units, units_by_sku, units_by_category
            )
        elif isinstance(rule, BundlePriceRule):
            stream, had_match = _stream_bundle_candidates(
                rule, rule_order, units, units_by_sku, units_by_category
            )
        else:
            stream, had_match = _stream_order_rule_candidate(rule, rule_order, cart)

        if not had_match:
            rejected_rules.append(
                RejectedPromotion(
                    rule=rule.rule_id, reason=RejectionReason.NO_MATCHING_UNITS
                )
            )
            continue

        rule_emitted = 0
        rule_capped = False
        timed_out_mid_stream = False
        for cand in stream:
            if (
                deadline_perf is not None
                and (rule_emitted & 31) == 31
                and time.perf_counter() >= deadline_perf
            ):
                is_complete = False
                rule_capped = True
                timed_out_mid_stream = True
                break
            if (
                rule_emitted >= max_candidates_per_rule
                or len(all_candidates) >= max_total_candidates
            ):
                # A (cap + 1)-th valid candidate exists -> search space is strictly incomplete.
                is_complete = False
                rule_capped = True
                break
            all_candidates.append(cand)
            rule_emitted += 1

        if rule_capped:
            capped_rule_ids.append(rule.rule_id)
        elif rule_emitted == 0:
            rejected_rules.append(
                RejectedPromotion(
                    rule=rule.rule_id, reason=RejectionReason.ZERO_SAVING
                )
            )
        if timed_out_mid_stream:
            _reject_unprocessed_rules(rule_order + 1)
            break

    return CandidateGenerationResult(
        candidates=tuple(all_candidates),
        rejected_rules=tuple(rejected_rules),
        is_search_space_complete=is_complete,
        capped_rule_ids=tuple(capped_rule_ids),
        total_candidates_generated=len(all_candidates),
    )
