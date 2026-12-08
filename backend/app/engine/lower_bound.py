"""Admissible lower-bound evaluator for Branch-and-Bound pricing search."""

from __future__ import annotations

from dataclasses import dataclass

from app.engine.search_state import (
    KIND_ORDER_FIXED,
    KIND_ORDER_PCT,
    KIND_UNIT_PCT,
    DecisionGroup,
    SearchPlan,
    SearchState,
)
from app.financial.money import BPS_HALF_ROUND, BPS_SCALE


@dataclass(frozen=True, slots=True)
class LowerBoundBreakdown:
    """Detailed decomposition of the admissible lower bound at a DFS node."""

    rem_subtotal_minor: int
    ub_units_with_ns_minor: int
    ub_units_st_only_minor: int
    max_ns_order_minor: int
    ub_stackable_order_minor: int
    ub_extension_minor: int
    lower_bound_minor: int


def _pct_fast(amount: int, bps: int) -> int:
    if amount <= 0 or bps <= 0:
        return 0
    if bps >= BPS_SCALE:
        return amount
    disc = (amount * bps + BPS_HALF_ROUND) // BPS_SCALE
    return disc if disc <= amount else amount


def compute_lower_bound_breakdown(
    state: SearchState,
    groups: tuple[DecisionGroup, ...],
    group_idx: int,
    *,
    plan: SearchPlan | None = None,
) -> LowerBoundBreakdown:
    """Compute the admissible lower bound and its diagnostic components.

    Guarantee:
        For every search node N and every valid completion S extending N,
            lower_bound(N) <= Payable(S).
    """
    rem_subtotal = state.rem_subtotal
    n_groups = len(groups)
    if rem_subtotal <= 0 or group_idx >= n_groups:
        rem = rem_subtotal if rem_subtotal > 0 else 0
        return LowerBoundBreakdown(
            rem_subtotal_minor=rem,
            ub_units_with_ns_minor=0,
            ub_units_st_only_minor=0,
            max_ns_order_minor=0,
            ub_stackable_order_minor=0,
            ub_extension_minor=0,
            lower_bound_minor=rem,
        )

    unit_rem = state.unit_rem
    n_units = len(unit_rem)

    if plan is not None:
        rule_id_to_idx = plan.rule_id_to_idx
        excl_to_idx = plan.excl_to_idx
        n_rules = plan.n_rules
        n_excl = plan.n_excl
    else:
        rule_id_to_idx = {}
        excl_to_idx = {}
        for g in groups:
            for fc in g.fast_options:
                if fc.rule_id not in rule_id_to_idx:
                    rule_id_to_idx[fc.rule_id] = fc.rule_idx
                if fc.excl_group is not None and fc.excl_group not in excl_to_idx:
                    excl_to_idx[fc.excl_group] = fc.excl_idx
        n_rules = len(rule_id_to_idx)
        n_excl = len(excl_to_idx)

    # Map sparse state dictionaries once into dense O(1) arrays
    state_excl_owner = [-1] * n_excl
    for e_name, owner_rid in state.excl_to_rule.items():
        e_idx = excl_to_idx.get(e_name)
        r_idx = rule_id_to_idx.get(owner_rid)
        if e_idx is not None and r_idx is not None:
            state_excl_owner[e_idx] = r_idx

    state_rule_mask = [0] * n_rules
    for rid, m in state.rule_unit_masks.items():
        r_idx = rule_id_to_idx.get(rid)
        if r_idx is not None:
            state_rule_mask[r_idx] = m

    state_ord_applied = [False] * n_rules
    for rid in state.applied_order_rules:
        r_idx = rule_id_to_idx.get(rid)
        if r_idx is not None:
            state_ord_applied[r_idx] = True

    bxgy_committed = [0] * n_rules
    bxgy_reachable = [0] * n_rules
    for rid, tc in state.bxgy_tier_counts.items():
        r_idx = rule_id_to_idx.get(rid)
        if r_idx is not None:
            bxgy_committed[r_idx] = tc
            bxgy_reachable[r_idx] = tc

    bxgy_rew_mask = [0] * n_rules
    for rid, rm in state.bxgy_reward_masks.items():
        r_idx = rule_id_to_idx.get(rid)
        if r_idx is not None:
            bxgy_rew_mask[r_idx] = rm

    ns_cap = [0] * n_units
    st_cap = [0] * n_units
    free_ns_cap = [0] * n_units
    free_st_cap = [0] * n_units

    # Map stackable (rule_idx, unit) and unclaimed exclusivity (rule_idx, unit)
    # via sparse integer keys ((r_idx << 16) | u) so only active entries are allocated.
    st_ru_dict: dict[int, int] = {}
    free_st_ru_dict: dict[int, int] = {}
    excl_ru_dict: dict[int, int] = {}

    has_unclaimed_excl = False
    free_max_ns_ord = 0
    free_st_ord_total = 0

    excl_rule_group_idx: list[int] = [-1] * n_rules
    excl_rule_ord_ub: list[int] = [0] * n_rules
    excl_rule_unit_sum: list[int] = [0] * n_rules
    active_excl_rules: list[int] = []

    max_ns_ord = 0
    excl_st_ord = [0] * n_excl
    ungrouped_st_ord = 0

    ns_unit_mask = state.ns_unit_mask
    has_ns_unit = state.has_non_stackable_unit
    has_ns_order = state.has_non_stackable_order

    for g_idx in range(group_idx, n_groups):
        grp = groups[g_idx]

        req_r_idx = grp.required_bxgy_rule_idx
        if req_r_idx >= 0:
            if grp.required_bxgy_tier != bxgy_reachable[req_r_idx] + 1:
                continue

        tier_had_compatible = False

        for fc in grp.fast_options:
            r_idx = fc.rule_idx
            e_idx = fc.excl_idx
            is_unclaimed_excl = False

            if e_idx >= 0:
                owner = state_excl_owner[e_idx]
                if owner >= 0:
                    if owner != r_idx:
                        continue
                else:
                    is_unclaimed_excl = True
                    has_unclaimed_excl = True

            if fc.is_order:
                if state_ord_applied[r_idx]:
                    continue
                if not fc.stackable and (has_ns_unit or has_ns_order):
                    continue
                if fc.threshold_minor > rem_subtotal:
                    continue

                if fc.kind == KIND_ORDER_FIXED:
                    d_ord = (
                        fc.fixed_amount_minor
                        if fc.fixed_amount_minor <= rem_subtotal
                        else rem_subtotal
                    )
                elif fc.kind == KIND_ORDER_PCT:
                    d_ord = _pct_fast(rem_subtotal, fc.percent_bps)
                else:  # pragma: no cover
                    continue

                if d_ord <= 0:
                    continue

                if not fc.stackable:
                    if d_ord > max_ns_ord:
                        max_ns_ord = d_ord
                    if not is_unclaimed_excl and d_ord > free_max_ns_ord:
                        free_max_ns_ord = d_ord
                else:
                    if e_idx >= 0:
                        if d_ord > excl_st_ord[e_idx]:
                            excl_st_ord[e_idx] = d_ord
                    else:
                        ungrouped_st_ord += d_ord
                    if not is_unclaimed_excl:
                        free_st_ord_total += d_ord

                if is_unclaimed_excl:
                    if excl_rule_group_idx[r_idx] < 0:
                        excl_rule_group_idx[r_idx] = e_idx
                        active_excl_rules.append(r_idx)
                    if d_ord > excl_rule_ord_ub[r_idx]:
                        excl_rule_ord_ub[r_idx] = d_ord
                continue

            # Unit / multi-unit candidate
            if not fc.stackable:
                if has_ns_order or (ns_unit_mask & fc.unit_mask) != 0:
                    continue
            if (state_rule_mask[r_idx] & fc.unit_mask) != 0:
                continue

            if fc.is_bxgy and fc.application_tier == bxgy_committed[r_idx] + 1:
                req = fc.required_prior_reward_mask
                if (bxgy_rew_mask[r_idx] & req) != req:
                    continue

            tier_had_compatible = True
            r_shift = r_idx << 16

            # In Phase A (non-stackable), unit_rem[u] equals pre-discount price on uncovered units,
            # so planned unit_direct_discounts already gives the exact discount without _pct_fast().
            if fc.kind == KIND_UNIT_PCT and fc.stackable:
                bps = fc.percent_bps
                for u in fc.unit_indices:
                    du = _pct_fast(unit_rem[u], bps)
                    if du <= 0:
                        continue
                    pos = r_shift | u
                    prev = st_ru_dict.get(pos, 0)
                    if du > prev:
                        st_ru_dict[pos] = du
                        st_cap[u] += du - prev
                    if not is_unclaimed_excl:
                        fprev = free_st_ru_dict.get(pos, 0)
                        if du > fprev:
                            free_st_ru_dict[pos] = du
                            free_st_cap[u] += du - fprev
                    else:
                        if excl_rule_group_idx[r_idx] < 0:
                            excl_rule_group_idx[r_idx] = e_idx
                            active_excl_rules.append(r_idx)
                        eprev = excl_ru_dict.get(pos, 0)
                        if du > eprev:
                            excl_ru_dict[pos] = du
                            excl_rule_unit_sum[r_idx] += du - eprev
            else:
                for u, planned_d in fc.unit_direct_discounts:
                    rem_u = unit_rem[u]
                    du = planned_d if planned_d <= rem_u else rem_u
                    if du <= 0:
                        continue
                    if not fc.stackable:
                        if du > ns_cap[u]:
                            ns_cap[u] = du
                        if not is_unclaimed_excl and du > free_ns_cap[u]:
                            free_ns_cap[u] = du
                    else:
                        pos = r_shift | u
                        prev = st_ru_dict.get(pos, 0)
                        if du > prev:
                            st_ru_dict[pos] = du
                            st_cap[u] += du - prev
                        if not is_unclaimed_excl:
                            fprev = free_st_ru_dict.get(pos, 0)
                            if du > fprev:
                                free_st_ru_dict[pos] = du
                                free_st_cap[u] += du - fprev
                    if is_unclaimed_excl:
                        if excl_rule_group_idx[r_idx] < 0:
                            excl_rule_group_idx[r_idx] = e_idx
                            active_excl_rules.append(r_idx)
                        pos = r_shift | u
                        eprev = excl_ru_dict.get(pos, 0)
                        if du > eprev:
                            excl_ru_dict[pos] = du
                            excl_rule_unit_sum[r_idx] += du - eprev

        if req_r_idx >= 0 and tier_had_compatible:
            bxgy_reachable[req_r_idx] = grp.required_bxgy_tier

    ub_units_with_ns = 0
    ub_units_st_only = 0
    for u in range(n_units):
        rem_u = unit_rem[u]
        if rem_u <= 0:
            continue
        st_u = st_cap[u]
        tot_u = ns_cap[u] + st_u
        ub_units_with_ns += rem_u if tot_u > rem_u else tot_u
        ub_units_st_only += rem_u if st_u > rem_u else st_u

    ub_st_ord = ungrouped_st_ord + sum(excl_st_ord)
    case1 = ub_units_with_ns + ub_st_ord
    case2 = ub_units_st_only + max_ns_ord + ub_st_ord
    ub_candidate = case1 if case1 >= case2 else case2

    if has_unclaimed_excl:
        free_u_ns = 0
        free_u_st = 0
        for u in range(n_units):
            rem_u = unit_rem[u]
            if rem_u <= 0:
                continue
            fst = free_st_cap[u]
            ftot = free_ns_cap[u] + fst
            free_u_ns += rem_u if ftot > rem_u else ftot
            free_u_st += rem_u if fst > rem_u else fst
        f_case1 = free_u_ns + free_st_ord_total
        f_case2 = free_u_st + free_max_ns_ord + free_st_ord_total
        bound_free = f_case1 if f_case1 >= f_case2 else f_case2

        excl_group_max = [0] * n_excl
        for r_idx in active_excl_rules:
            e_idx = excl_rule_group_idx[r_idx]
            r_ub = excl_rule_ord_ub[r_idx] + excl_rule_unit_sum[r_idx]
            if r_ub > rem_subtotal:
                r_ub = rem_subtotal
            if r_ub > excl_group_max[e_idx]:
                excl_group_max[e_idx] = r_ub

        bound2 = bound_free + sum(excl_group_max)
        if bound2 < ub_candidate:
            ub_candidate = bound2

    ub_ext = rem_subtotal if ub_candidate >= rem_subtotal else ub_candidate
    lb = rem_subtotal - ub_ext

    return LowerBoundBreakdown(
        rem_subtotal_minor=rem_subtotal,
        ub_units_with_ns_minor=ub_units_with_ns,
        ub_units_st_only_minor=ub_units_st_only,
        max_ns_order_minor=max_ns_ord,
        ub_stackable_order_minor=ub_st_ord,
        ub_extension_minor=ub_ext,
        lower_bound_minor=lb,
    )


def compute_subtree_lower_bound(
    state: SearchState,
    groups: tuple[DecisionGroup, ...],
    group_idx: int,
    *,
    plan: SearchPlan | None = None,
) -> int:
    """Return the integer admissible lower bound on Payable(S) for all completions S."""
    return compute_lower_bound_breakdown(
        state, groups, group_idx, plan=plan
    ).lower_bound_minor
