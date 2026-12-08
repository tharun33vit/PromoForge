"""Reversible Branch-and-Bound search state, decision grouping, and static suffix plan."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Sequence

from app.domain.cart import Cart
from app.domain.promotions import (
    BuyXGetYRule,
    FixedReward,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    PercentageReward,
)
from app.engine.candidate_generator import PromotionCandidate
from app.financial.money import calculate_percentage_discount_minor

CanonicalKey = tuple[int, str, int, tuple[int, ...], tuple[int, ...]]
ScoreKey = tuple[int, tuple[CanonicalKey, ...]]

PhaseKind = Literal["A_NS_UNIT", "B_ST_UNIT", "C_ORDER"]

# Integer kind tags for fast lower-bound inner loop without isinstance dispatch
KIND_UNIT_FIXED_OR_MULTI = 0
KIND_UNIT_PCT = 1
KIND_ORDER_FIXED = 2
KIND_ORDER_PCT = 3


def candidate_canonical_key(candidate: PromotionCandidate) -> CanonicalKey:
    """Deterministic canonical tie-break key for a single PromotionCandidate."""
    return (
        -candidate.rule.priority,
        candidate.rule.rule_id,
        candidate.application_tier,
        candidate.unit_indices,
        candidate.reward_unit_indices,
    )


def compute_score_key(
    payable_minor: int, candidates: Sequence[PromotionCandidate]
) -> ScoreKey:
    """Lexicographic optimization score key: lower payable first, then canonical tie-break."""
    canonical = sorted(candidates, key=candidate_canonical_key)
    return (
        payable_minor,
        tuple(candidate_canonical_key(c) for c in canonical),
    )


@dataclass(frozen=True, slots=True)
class FastCandidateMeta:
    """Pre-extracted scalar metadata for fast lower-bound and dominance checks."""

    kind: int
    rule_id: str
    rule_idx: int
    excl_group: str | None
    excl_idx: int
    stackable: bool
    is_order: bool
    is_bxgy: bool
    application_tier: int
    unit_mask: int
    required_prior_reward_mask: int
    unit_indices: tuple[int, ...]
    unit_direct_discounts: tuple[tuple[int, int], ...]
    percent_bps: int
    threshold_minor: int
    fixed_amount_minor: int
    saving_minor: int


@dataclass(frozen=True, slots=True)
class DecisionGroup:
    """A single branching decision point in the Phase A -> B -> C search tree."""

    phase: PhaseKind
    group_kind: Literal["single", "ns_unit_slot", "bxgy_tier"]
    options: tuple[PromotionCandidate, ...]
    fast_options: tuple[FastCandidateMeta, ...] = ()
    required_bxgy_rule_id: str | None = None
    required_bxgy_rule_idx: int = -1
    required_bxgy_tier: int = 0
    unit_bit: int = 0
    all_excl_groups: tuple[str, ...] = ()
    has_non_stackable: bool = False


@dataclass(frozen=True, slots=True)
class SearchPlan:
    """Compiled decision groups plus static suffix masks and bounds for O(1) dominance checks."""

    groups: tuple[DecisionGroup, ...]
    n_rules: int
    n_excl: int
    rule_id_to_idx: dict[str, int]
    excl_to_idx: dict[str, int]
    suffix_st_unit_mask: tuple[int, ...]
    suffix_st_pct_mask: tuple[int, ...]
    suffix_unit_ub: tuple[int, ...]
    st_multi_unit_mask: int
    max_order_threshold: int
    has_order_pct: bool
    max_fixed_order_sum: int
    unit_st_chain: tuple[tuple[tuple[int, bool, int], ...], ...]


@dataclass(frozen=True, slots=True)
class _UndoRecord:
    """Minimal diff to reverse a single candidate selection in O(|u|) time."""

    candidate: PromotionCandidate
    unit_deltas: tuple[tuple[int, int], ...]
    rem_subtotal_delta: int
    prev_has_ns_unit: bool
    prev_has_ns_order: bool
    prev_ns_unit_mask: int
    prev_rule_unit_mask: int | None
    added_excl_group: str | None
    added_applied_order_rule: str | None
    prev_bxgy_tier_count: int | None
    prev_bxgy_reward_mask: int | None


@dataclass(slots=True)
class SearchState:
    """Mutable backtracking state with O(|u|) reversible push/pop transitions.

    Invariant:
        - `rem_subtotal == sum(unit_rem)` during Phase A & B.
        - During Phase C, `rem_subtotal` tracks post-order remaining subtotal
          (while `unit_rem` preserves post-unit remaining prices).
    """

    unit_rem: list[int]
    rem_subtotal: int
    selected: list[PromotionCandidate] = field(default_factory=list)
    undo_stack: list[_UndoRecord] = field(default_factory=list)

    ns_unit_mask: int = 0
    has_non_stackable_unit: bool = False
    has_non_stackable_order: bool = False

    excl_to_rule: dict[str, str] = field(default_factory=dict)
    rule_unit_masks: dict[str, int] = field(default_factory=dict)
    applied_order_rules: set[str] = field(default_factory=set)

    bxgy_tier_counts: dict[str, int] = field(default_factory=dict)
    bxgy_reward_masks: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_cart(cls, cart: Cart) -> SearchState:
        """Create initial search state with all units at full pre-discount price."""
        prices = [u.unit_price_minor for u in cart.units]
        return cls(unit_rem=prices, rem_subtotal=sum(prices))

    def can_select(self, cand: PromotionCandidate) -> bool:
        """Return True iff adding `cand` preserves all static and dynamic constraints."""
        rule = cand.rule
        rid = rule.rule_id

        excl = rule.exclusivity_group
        if excl is not None:
            owner = self.excl_to_rule.get(excl)
            if owner is not None and owner != rid:
                return False

        if cand.scope == "order":
            if rid in self.applied_order_rules:
                return False
            if not rule.stackable and (
                self.has_non_stackable_unit or self.has_non_stackable_order
            ):
                return False
            if (
                isinstance(rule, OrderSpendThresholdRule)
                and self.rem_subtotal < rule.threshold_minor
            ):
                return False
            reward = rule.reward
            if isinstance(reward, FixedReward):
                disc = min(self.rem_subtotal, reward.amount_minor)
            elif isinstance(reward, PercentageReward):
                disc = calculate_percentage_discount_minor(
                    self.rem_subtotal, reward.percent_bps
                )
            else:  # pragma: no cover
                disc = 0
            return disc > 0

        if not rule.stackable:
            if self.has_non_stackable_order:
                return False
            if (self.ns_unit_mask & cand.unit_mask) != 0:
                return False

        prev_mask = self.rule_unit_masks.get(rid, 0)
        if (prev_mask & cand.unit_mask) != 0:
            return False

        if isinstance(rule, BuyXGetYRule):
            expected_tier = self.bxgy_tier_counts.get(rid, 0) + 1
            if cand.application_tier != expected_tier:
                return False
            cur_reward_mask = self.bxgy_reward_masks.get(rid, 0)
            if (
                cur_reward_mask & cand.required_prior_reward_mask
            ) != cand.required_prior_reward_mask:
                return False

        if isinstance(rule, PercentageDiscountRule):
            saving = sum(
                calculate_percentage_discount_minor(self.unit_rem[u], rule.percent_bps)
                for u in cand.unit_indices
            )
        else:
            saving = sum(
                min(self.unit_rem[u], planned)
                for u, planned in cand.unit_direct_discounts
            )
        return saving > 0

    def can_select_fast(self, fc: FastCandidateMeta) -> bool:
        """Fast scalar/bitmask equivalent of `can_select()` using pre-extracted metadata."""
        rid = fc.rule_id
        excl = fc.excl_group
        if excl is not None:
            owner = self.excl_to_rule.get(excl)
            if owner is not None and owner != rid:
                return False

        if fc.is_order:
            if rid in self.applied_order_rules:
                return False
            if not fc.stackable and (
                self.has_non_stackable_unit or self.has_non_stackable_order
            ):
                return False
            rem_sub = self.rem_subtotal
            if fc.threshold_minor >= 0 and rem_sub < fc.threshold_minor:
                return False
            if fc.kind == KIND_ORDER_FIXED:
                return min(rem_sub, fc.fixed_amount_minor) > 0
            return calculate_percentage_discount_minor(rem_sub, fc.percent_bps) > 0

        if not fc.stackable:
            if self.has_non_stackable_order or (self.ns_unit_mask & fc.unit_mask) != 0:
                return False

        if (self.rule_unit_masks.get(rid, 0) & fc.unit_mask) != 0:
            return False

        if fc.is_bxgy:
            if fc.application_tier != self.bxgy_tier_counts.get(rid, 0) + 1:
                return False
            req = fc.required_prior_reward_mask
            if (self.bxgy_reward_masks.get(rid, 0) & req) != req:
                return False

        unit_rem = self.unit_rem
        if fc.kind == KIND_UNIT_PCT:
            bps = fc.percent_bps
            for u in fc.unit_indices:
                if calculate_percentage_discount_minor(unit_rem[u], bps) > 0:
                    return True
            return False

        for u, planned in fc.unit_direct_discounts:
            if unit_rem[u] > 0 and planned > 0:
                return True
        return False

    def try_push(self, cand: PromotionCandidate) -> bool:
        """Apply `cand` in place and record undo diff; return False if invalid/0-saving."""
        rule = cand.rule
        rid = rule.rule_id

        excl = rule.exclusivity_group
        added_excl: str | None = None
        if excl is not None:
            owner = self.excl_to_rule.get(excl)
            if owner is not None and owner != rid:
                return False
            if owner is None:
                added_excl = excl

        if cand.scope == "order":
            if rid in self.applied_order_rules:
                return False
            if not rule.stackable and (
                self.has_non_stackable_unit or self.has_non_stackable_order
            ):
                return False
            if (
                isinstance(rule, OrderSpendThresholdRule)
                and self.rem_subtotal < rule.threshold_minor
            ):
                return False
            reward = rule.reward
            if isinstance(reward, FixedReward):
                disc = min(self.rem_subtotal, reward.amount_minor)
            elif isinstance(reward, PercentageReward):
                disc = calculate_percentage_discount_minor(
                    self.rem_subtotal, reward.percent_bps
                )
            else:  # pragma: no cover
                return False
            if disc <= 0:
                return False

            prev_ns_ord = self.has_non_stackable_order
            if added_excl is not None:
                self.excl_to_rule[added_excl] = rid
            self.applied_order_rules.add(rid)
            if not rule.stackable:
                self.has_non_stackable_order = True
            self.rem_subtotal -= disc
            self.selected.append(cand)
            self.undo_stack.append(
                _UndoRecord(
                    candidate=cand,
                    unit_deltas=(),
                    rem_subtotal_delta=disc,
                    prev_has_ns_unit=self.has_non_stackable_unit,
                    prev_has_ns_order=prev_ns_ord,
                    prev_ns_unit_mask=self.ns_unit_mask,
                    prev_rule_unit_mask=None,
                    added_excl_group=added_excl,
                    added_applied_order_rule=rid,
                    prev_bxgy_tier_count=None,
                    prev_bxgy_reward_mask=None,
                )
            )
            return True

        if not rule.stackable:
            if self.has_non_stackable_order:
                return False
            if (self.ns_unit_mask & cand.unit_mask) != 0:
                return False

        prev_mask = self.rule_unit_masks.get(rid, 0)
        if (prev_mask & cand.unit_mask) != 0:
            return False

        is_bxgy = isinstance(rule, BuyXGetYRule)
        prev_tier: int | None = None
        prev_rew_mask: int | None = None
        if is_bxgy:
            prev_tier = self.bxgy_tier_counts.get(rid, 0)
            if cand.application_tier != prev_tier + 1:
                return False
            prev_rew_mask = self.bxgy_reward_masks.get(rid, 0)
            if (
                prev_rew_mask & cand.required_prior_reward_mask
            ) != cand.required_prior_reward_mask:
                return False

        unit_deltas_list: list[tuple[int, int]] = []
        total_saving = 0
        if isinstance(rule, PercentageDiscountRule):
            bps = rule.percent_bps
            for u in cand.unit_indices:
                d = calculate_percentage_discount_minor(self.unit_rem[u], bps)
                if d > 0:
                    unit_deltas_list.append((u, d))
                    total_saving += d
        else:
            for u, planned in cand.unit_direct_discounts:
                d = min(self.unit_rem[u], planned)
                if d > 0:
                    unit_deltas_list.append((u, d))
                    total_saving += d

        if total_saving <= 0:
            return False

        prev_has_ns_unit = self.has_non_stackable_unit
        prev_ns_unit_mask = self.ns_unit_mask

        if added_excl is not None:
            self.excl_to_rule[added_excl] = rid
        self.rule_unit_masks[rid] = prev_mask | cand.unit_mask
        if not rule.stackable:
            self.has_non_stackable_unit = True
            self.ns_unit_mask |= cand.unit_mask
        if is_bxgy:
            assert prev_tier is not None and prev_rew_mask is not None
            self.bxgy_tier_counts[rid] = prev_tier + 1
            self.bxgy_reward_masks[rid] = prev_rew_mask | cand.reward_unit_mask

        for u, d in unit_deltas_list:
            self.unit_rem[u] -= d
        self.rem_subtotal -= total_saving
        self.selected.append(cand)
        self.undo_stack.append(
            _UndoRecord(
                candidate=cand,
                unit_deltas=tuple(unit_deltas_list),
                rem_subtotal_delta=total_saving,
                prev_has_ns_unit=prev_has_ns_unit,
                prev_has_ns_order=self.has_non_stackable_order,
                prev_ns_unit_mask=prev_ns_unit_mask,
                prev_rule_unit_mask=prev_mask,
                added_excl_group=added_excl,
                added_applied_order_rule=None,
                prev_bxgy_tier_count=prev_tier,
                prev_bxgy_reward_mask=prev_rew_mask,
            )
        )
        return True

    def pop(self) -> None:
        """Undo the most recent `try_push()` transition in O(|u|) time."""
        rec = self.undo_stack.pop()
        self.selected.pop()
        rid = rec.candidate.rule.rule_id

        for u, d in rec.unit_deltas:
            self.unit_rem[u] += d
        self.rem_subtotal += rec.rem_subtotal_delta

        self.has_non_stackable_unit = rec.prev_has_ns_unit
        self.has_non_stackable_order = rec.prev_has_ns_order
        self.ns_unit_mask = rec.prev_ns_unit_mask

        if rec.added_excl_group is not None:
            self.excl_to_rule.pop(rec.added_excl_group, None)
        if rec.added_applied_order_rule is not None:
            self.applied_order_rules.discard(rec.added_applied_order_rule)
        if rec.prev_rule_unit_mask is not None:
            if rec.prev_rule_unit_mask == 0:
                self.rule_unit_masks.pop(rid, None)
            else:
                self.rule_unit_masks[rid] = rec.prev_rule_unit_mask
        if rec.prev_bxgy_tier_count is not None:
            if rec.prev_bxgy_tier_count == 0:
                self.bxgy_tier_counts.pop(rid, None)
            else:
                self.bxgy_tier_counts[rid] = rec.prev_bxgy_tier_count
        if rec.prev_bxgy_reward_mask is not None:
            if rec.prev_bxgy_reward_mask == 0:
                self.bxgy_reward_masks.pop(rid, None)
            else:
                self.bxgy_reward_masks[rid] = rec.prev_bxgy_reward_mask


def _build_fast_meta(
    cand: PromotionCandidate,
    rule_id_to_idx: dict[str, int],
    excl_to_idx: dict[str, int],
) -> FastCandidateMeta:
    rule = cand.rule
    rid = rule.rule_id
    r_idx = rule_id_to_idx.setdefault(rid, len(rule_id_to_idx))
    excl = rule.exclusivity_group
    e_idx = excl_to_idx.setdefault(excl, len(excl_to_idx)) if excl is not None else -1

    is_order = cand.scope == "order"
    is_bxgy = isinstance(rule, BuyXGetYRule)
    pct_bps = 0
    thresh = -1
    fixed_amt = 0

    if is_order:
        if isinstance(rule, OrderSpendThresholdRule):
            thresh = rule.threshold_minor
        reward = rule.reward
        if isinstance(reward, FixedReward):
            kind = KIND_ORDER_FIXED
            fixed_amt = reward.amount_minor
        else:
            kind = KIND_ORDER_PCT
            pct_bps = reward.percent_bps
    elif isinstance(rule, PercentageDiscountRule):
        kind = KIND_UNIT_PCT
        pct_bps = rule.percent_bps
    else:
        kind = KIND_UNIT_FIXED_OR_MULTI

    return FastCandidateMeta(
        kind=kind,
        rule_id=rid,
        rule_idx=r_idx,
        excl_group=excl,
        excl_idx=e_idx,
        stackable=rule.stackable,
        is_order=is_order,
        is_bxgy=is_bxgy,
        application_tier=cand.application_tier,
        unit_mask=cand.unit_mask,
        required_prior_reward_mask=cand.required_prior_reward_mask,
        unit_indices=cand.unit_indices,
        unit_direct_discounts=cand.unit_direct_discounts,
        percent_bps=pct_bps,
        threshold_minor=thresh,
        fixed_amount_minor=fixed_amt,
        saving_minor=cand.saving_minor,
    )


def build_search_plan(
    candidates: Sequence[PromotionCandidate],
    *,
    n_units: int = 0,
) -> SearchPlan:
    """Build Phase A -> B -> C decision groups plus suffix masks for bounds and dominance."""
    rule_id_to_idx: dict[str, int] = {}
    excl_to_idx: dict[str, int] = {}

    ns_multi: list[PromotionCandidate] = []
    ns_single_by_unit: dict[int, list[PromotionCandidate]] = {}
    st_units: list[PromotionCandidate] = []
    order_cands: list[PromotionCandidate] = []

    max_u_idx = n_units - 1
    for c in candidates:
        if c.unit_indices:
            m = max(c.unit_indices)
            if m > max_u_idx:
                max_u_idx = m
        if c.scope == "order":
            order_cands.append(c)
        elif not c.rule.stackable:
            if c.scope == "unit" and len(c.unit_indices) == 1:
                ns_single_by_unit.setdefault(c.unit_indices[0], []).append(c)
            else:
                ns_multi.append(c)
        else:
            st_units.append(c)

    raw_groups: list[DecisionGroup] = []

    # --- Phase A ---
    ns_bxgy_by_rule: dict[str, dict[int, list[PromotionCandidate]]] = {}
    ns_other_multi: list[PromotionCandidate] = []
    for c in ns_multi:
        if isinstance(c.rule, BuyXGetYRule):
            ns_bxgy_by_rule.setdefault(c.rule.rule_id, {}).setdefault(
                c.application_tier, []
            ).append(c)
        else:
            ns_other_multi.append(c)

    multi_entries: list[tuple[int, str, list[DecisionGroup]]] = []
    for rid, tier_map in ns_bxgy_by_rule.items():
        tier_groups: list[DecisionGroup] = []
        best_rule_saving = max(c.saving_minor for opts in tier_map.values() for c in opts)
        for tier in sorted(tier_map.keys()):
            opts = sorted(
                tier_map[tier],
                key=lambda c: (-c.saving_minor, candidate_canonical_key(c)),
            )
            f_opts = tuple(
                _build_fast_meta(o, rule_id_to_idx, excl_to_idx) for o in opts
            )
            excls = tuple(
                sorted({fo.excl_group for fo in f_opts if fo.excl_group is not None})
            )
            tier_groups.append(
                DecisionGroup(
                    phase="A_NS_UNIT",
                    group_kind="bxgy_tier",
                    options=tuple(opts),
                    fast_options=f_opts,
                    required_bxgy_rule_id=rid,
                    required_bxgy_rule_idx=rule_id_to_idx[rid],
                    required_bxgy_tier=tier,
                    all_excl_groups=excls,
                    has_non_stackable=True,
                )
            )
        multi_entries.append((-best_rule_saving, rid, tier_groups))

    for c in ns_other_multi:
        fo = _build_fast_meta(c, rule_id_to_idx, excl_to_idx)
        grp = DecisionGroup(
            phase="A_NS_UNIT",
            group_kind="single",
            options=(c,),
            fast_options=(fo,),
            all_excl_groups=(fo.excl_group,) if fo.excl_group is not None else (),
            has_non_stackable=True,
        )
        multi_entries.append((-c.saving_minor, c.candidate_id, [grp]))

    multi_entries.sort(key=lambda item: (item[0], item[1]))
    for _, _, grp_list in multi_entries:
        raw_groups.extend(grp_list)

    slot_entries: list[tuple[int, int, DecisionGroup]] = []
    for u_idx, opts in ns_single_by_unit.items():
        sorted_opts = tuple(
            sorted(opts, key=lambda c: (-c.saving_minor, candidate_canonical_key(c)))
        )
        f_opts = tuple(
            _build_fast_meta(o, rule_id_to_idx, excl_to_idx) for o in sorted_opts
        )
        excls = tuple(
            sorted({fo.excl_group for fo in f_opts if fo.excl_group is not None})
        )
        slot_entries.append(
            (
                -sorted_opts[0].saving_minor,
                u_idx,
                DecisionGroup(
                    phase="A_NS_UNIT",
                    group_kind="ns_unit_slot",
                    options=sorted_opts,
                    fast_options=f_opts,
                    unit_bit=1 << u_idx,
                    all_excl_groups=excls,
                    has_non_stackable=True,
                ),
            )
        )
    slot_entries.sort(key=lambda item: (item[0], item[1]))
    for _, _, slot_grp in slot_entries:
        raw_groups.append(slot_grp)

    # --- Phase B ---
    st_units_sorted = sorted(st_units, key=candidate_canonical_key)
    st_bxgy_buckets: dict[tuple[str, int], list[PromotionCandidate]] = {}
    st_ordered_tokens: list[tuple[str, PromotionCandidate | tuple[str, int]]] = []
    seen_buckets: set[tuple[str, int]] = set()
    for c in st_units_sorted:
        if isinstance(c.rule, BuyXGetYRule):
            key = (c.rule.rule_id, c.application_tier)
            st_bxgy_buckets.setdefault(key, []).append(c)
            if key not in seen_buckets:
                seen_buckets.add(key)
                st_ordered_tokens.append(("bxgy", key))
        else:
            st_ordered_tokens.append(("single", c))

    st_multi_mask = 0
    for kind, payload in st_ordered_tokens:
        if kind == "bxgy":
            rid, tier = payload  # type: ignore[misc]
            opts = sorted(
                st_bxgy_buckets[(rid, tier)],
                key=lambda c: (-c.saving_minor, candidate_canonical_key(c)),
            )
            f_opts = tuple(
                _build_fast_meta(o, rule_id_to_idx, excl_to_idx) for o in opts
            )
            for fo in f_opts:
                st_multi_mask |= fo.unit_mask
            excl = f_opts[0].excl_group
            raw_groups.append(
                DecisionGroup(
                    phase="B_ST_UNIT",
                    group_kind="bxgy_tier",
                    options=tuple(opts),
                    fast_options=f_opts,
                    required_bxgy_rule_id=rid,
                    required_bxgy_rule_idx=rule_id_to_idx[rid],
                    required_bxgy_tier=tier,
                    all_excl_groups=(excl,) if excl is not None else (),
                    has_non_stackable=False,
                )
            )
        else:
            c = payload  # type: ignore[assignment]
            fo = _build_fast_meta(c, rule_id_to_idx, excl_to_idx)
            if len(fo.unit_indices) > 1:
                st_multi_mask |= fo.unit_mask
            raw_groups.append(
                DecisionGroup(
                    phase="B_ST_UNIT",
                    group_kind="single",
                    options=(c,),
                    fast_options=(fo,),
                    all_excl_groups=(fo.excl_group,) if fo.excl_group is not None else (),
                    has_non_stackable=False,
                )
            )

    # --- Phase C ---
    max_order_threshold = 0
    has_order_pct = False
    max_fixed_order_sum = 0
    order_sorted = sorted(order_cands, key=candidate_canonical_key)
    for c in order_sorted:
        fo = _build_fast_meta(c, rule_id_to_idx, excl_to_idx)
        if fo.threshold_minor > max_order_threshold:
            max_order_threshold = fo.threshold_minor
        if fo.kind == KIND_ORDER_PCT:
            has_order_pct = True
        elif fo.kind == KIND_ORDER_FIXED:
            max_fixed_order_sum += fo.fixed_amount_minor
        raw_groups.append(
            DecisionGroup(
                phase="C_ORDER",
                group_kind="single",
                options=(c,),
                fast_options=(fo,),
                all_excl_groups=(fo.excl_group,) if fo.excl_group is not None else (),
                has_non_stackable=not c.rule.stackable,
            )
        )

    # Compute suffix stackable masks & conservative unit-discount upper bounds backward
    n_groups = len(raw_groups)
    n_u = max_u_idx + 1 if max_u_idx >= 0 else 0

    suffix_st_mask = [0] * (n_groups + 1)
    suffix_st_pct = [0] * (n_groups + 1)
    suffix_unit_ub = [0] * (n_groups + 1)

    running_ns_max = [0] * n_u
    running_st_rule_unit: dict[tuple[int, int], int] = {}
    running_st_sum = [0] * n_u
    running_total_unit_ub = 0

    cur_st_mask = 0
    cur_st_pct = 0
    for i in range(n_groups - 1, -1, -1):
        grp = raw_groups[i]
        if grp.phase == "B_ST_UNIT":
            for fo in grp.fast_options:
                cur_st_mask |= fo.unit_mask
                if fo.kind == KIND_UNIT_PCT:
                    cur_st_pct |= fo.unit_mask
        if grp.phase != "C_ORDER":
            for fo in grp.fast_options:
                if not fo.stackable:
                    for u, du in fo.unit_direct_discounts:
                        if du > running_ns_max[u]:
                            running_total_unit_ub += du - running_ns_max[u]
                            running_ns_max[u] = du
                else:
                    for u, du in fo.unit_direct_discounts:
                        key = (fo.rule_idx, u)
                        prev = running_st_rule_unit.get(key, 0)
                        if du > prev:
                            diff = du - prev
                            running_st_rule_unit[key] = du
                            running_st_sum[u] += diff
                            running_total_unit_ub += diff
        suffix_st_mask[i] = cur_st_mask
        suffix_st_pct[i] = cur_st_pct
        suffix_unit_ub[i] = running_total_unit_ub

    # Compute per-unit ordered sequence of future single-unit B_ST_UNIT ops (gi, is_pct, amt_or_bps)
    st_chains_mut: list[list[tuple[int, bool, int]]] = [[] for _ in range(n_u)]
    for gi, grp in enumerate(raw_groups):
        if grp.phase == "B_ST_UNIT" and len(grp.fast_options) == 1:
            fo = grp.fast_options[0]
            if not fo.is_bxgy and len(fo.unit_indices) == 1:
                u = fo.unit_indices[0]
                if fo.kind == KIND_UNIT_PCT:
                    st_chains_mut[u].append((gi, True, fo.percent_bps))
                elif fo.unit_direct_discounts:
                    st_chains_mut[u].append((gi, False, fo.unit_direct_discounts[0][1]))

    return SearchPlan(
        groups=tuple(raw_groups),
        n_rules=len(rule_id_to_idx),
        n_excl=len(excl_to_idx),
        rule_id_to_idx=rule_id_to_idx,
        excl_to_idx=excl_to_idx,
        suffix_st_unit_mask=tuple(suffix_st_mask),
        suffix_st_pct_mask=tuple(suffix_st_pct),
        suffix_unit_ub=tuple(suffix_unit_ub),
        st_multi_unit_mask=st_multi_mask,
        max_order_threshold=max_order_threshold,
        has_order_pct=has_order_pct,
        max_fixed_order_sum=max_fixed_order_sum,
        unit_st_chain=tuple(tuple(ch) for ch in st_chains_mut),
    )


def build_decision_groups(
    candidates: Sequence[PromotionCandidate],
) -> tuple[DecisionGroup, ...]:
    """Partition candidates into Phase A -> Phase B -> Phase C decision groups."""
    return build_search_plan(candidates).groups
