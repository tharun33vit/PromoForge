"""Exclusivity-conditioned connected component decomposition solver (Phase 3).

Partitions non-order candidates into independent connected components by
(shared unit_index, shared rule_id), remaps each component onto compact local
unit indices 0..u_m-1, solves each reachable component exclusivity bitmask via
exact Branch-and-Bound, merges components using subset-disjoint 2^K DP (K <= 6),
and folds qualifying FixedReward order promotions while preserving exact global
payable optimality and deterministic canonical ScoreKey tie-breaking.
"""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Sequence

from app.domain.cart import Cart
from app.domain.promotions import (
    BundlePriceRule,
    FixedReward,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
)
from app.engine.candidate_generator import CandidateGenerationResult, PromotionCandidate
from app.engine.lower_bound import compute_subtree_lower_bound
from app.engine.search_state import (
    ScoreKey,
    SearchPlan,
    SearchState,
    candidate_canonical_key,
    compute_score_key,
)

MAX_DECOMPOSITION_EXCL_GROUPS = 6

BnBRunner = Callable[
    ...,
    tuple[
        int,
        tuple[PromotionCandidate, ...],
        int,
        int,
        bool,
        int | None,
        list[int],
    ],
]


@dataclass(frozen=True, slots=True)
class _LocalUnit:
    """Lightweight unit-price proxy matching SearchState.from_cart()."""

    unit_price_minor: int


@dataclass(frozen=True, slots=True)
class _LocalCart:
    """Lightweight cart proxy for compact component Branch-and-Bound solving."""

    units: tuple[_LocalUnit, ...]


@dataclass(frozen=True, slots=True)
class DecomposedSolveResult:
    """Outcome from decomposed component optimization (or fallback/budget abort)."""

    executed: bool
    best_payable_minor: int
    best_candidates: tuple[PromotionCandidate, ...]
    nodes_explored: int
    pruned_branches: int
    budget_exhausted: bool
    abort_node_lb: int | None
    num_components: int = 0
    largest_component_size: int = 0


def _remap_candidate_to_local(
    cand: PromotionCandidate,
    global_to_local: dict[int, int],
) -> PromotionCandidate:
    """Create a local-unit-indexed PromotionCandidate without mutating the original."""
    local_u_indices = tuple(global_to_local[u] for u in cand.unit_indices)
    local_u_mask = 0
    for lu in local_u_indices:
        local_u_mask |= 1 << lu

    local_discounts = tuple(
        (global_to_local[u], d) for u, d in cand.unit_direct_discounts
    )
    local_buy = tuple(global_to_local[u] for u in cand.buy_unit_indices)
    local_rew = tuple(global_to_local[u] for u in cand.reward_unit_indices)
    local_rew_mask = 0
    for lru in local_rew:
        local_rew_mask |= 1 << lru

    local_req_rew_mask = 0
    req_mask = cand.required_prior_reward_mask
    while req_mask:
        lsb = req_mask & -req_mask
        g_idx = lsb.bit_length() - 1
        local_req_rew_mask |= 1 << global_to_local[g_idx]
        req_mask ^= lsb

    return PromotionCandidate(
        candidate_id=cand.candidate_id,
        rule_order=cand.rule_order,
        rule=cand.rule,
        scope=cand.scope,
        unit_indices=local_u_indices,
        unit_mask=local_u_mask,
        applies_to_whole_order=cand.applies_to_whole_order,
        unit_direct_discounts=local_discounts,
        saving_minor=cand.saving_minor,
        application_tier=cand.application_tier,
        required_prior_tiers=cand.required_prior_tiers,
        buy_unit_indices=local_buy,
        reward_unit_indices=local_rew,
        reward_unit_mask=local_rew_mask,
        required_prior_reward_mask=local_req_rew_mask,
    )


def can_use_decomposition(
    *,
    cart: Cart,
    cand_gen: CandidateGenerationResult,
    plan: SearchPlan,
    max_nodes: int,
) -> bool:
    """Verify all mathematical preconditions for exact component decomposition.

    Preconditions:
        1. Complete candidate search space (never claim OPTIMAL on capped inputs).
        2. At least one candidate exists and node budget allows running decomposition.
        3. Distinct exclusivity groups K <= 6 (2^K <= 64 DP states).
        4. No non-stackable order-level candidate present.
        5. Safe global order margin: no PercentageReward in C_ORDER, worst-case
           post-unit remaining subtotal stays strictly > max_fixed_order_sum, and
           each order rule's threshold remains met even after all other order fixed
           rules deduct their amounts sequentially.
        6. No multi-rule stackable unit saturation, bundle overlap with stackable
           rules, or stackable-percentage rounding absorption that could create a
           strict-prefix equal-saving tie inside a component.
    """
    if not cand_gen.is_search_space_complete or not cand_gen.candidates:
        return False
    if max_nodes < max(64, len(cand_gen.candidates)):
        return False
    if plan.n_excl > MAX_DECOMPOSITION_EXCL_GROUPS:
        return False
    if plan.has_order_pct:
        return False

    rem_floor = cart.subtotal_minor - plan.suffix_unit_ub[0]
    if rem_floor <= plan.max_fixed_order_sum:
        return False

    n_units = len(cart.units)
    unit_ns_max = [0] * n_units
    unit_st_rule_disc: list[dict[str, int]] = [{} for _ in range(n_units)]
    unit_disc_rules: list[set[str]] = [set() for _ in range(n_units)]
    unit_rule_min_sav: list[dict[str, int]] = [{} for _ in range(n_units)]
    unit_st_pct_bps: list[dict[str, int]] = [{} for _ in range(n_units)]
    unit_has_bundle = [False] * n_units

    for c in cand_gen.candidates:
        rule = c.rule
        if c.scope == "order":
            if not rule.stackable:
                return False
            if isinstance(rule, OrderSpendThresholdRule):
                amt = (
                    rule.reward.amount_minor
                    if isinstance(rule.reward, FixedReward)
                    else 0
                )
                if (rem_floor - (plan.max_fixed_order_sum - amt)) < rule.threshold_minor:
                    return False
            continue

        rid = rule.rule_id
        if isinstance(rule, BundlePriceRule):
            for u in c.unit_indices:
                unit_disc_rules[u].add(rid)
                unit_has_bundle[u] = True
            for u, disc in c.unit_direct_discounts:
                if not rule.stackable:
                    if disc > unit_ns_max[u]:
                        unit_ns_max[u] = disc
                else:
                    prev = unit_st_rule_disc[u].get(rid, 0)
                    if disc > prev:
                        unit_st_rule_disc[u][rid] = disc
            continue

        is_pct = isinstance(rule, PercentageDiscountRule)
        for u, disc in c.unit_direct_discounts:
            unit_disc_rules[u].add(rid)
            if not rule.stackable:
                if disc > unit_ns_max[u]:
                    unit_ns_max[u] = disc
            else:
                prev = unit_st_rule_disc[u].get(rid, 0)
                if disc > prev:
                    unit_st_rule_disc[u][rid] = disc
                if is_pct:
                    unit_st_pct_bps[u][rid] = rule.percent_bps
            if is_pct:
                # Defer exact percentage lower-bound to min_rem check (-bps encoded as < 0)
                unit_rule_min_sav[u][rid] = -rule.percent_bps
            else:
                unit_rule_min_sav[u][rid] = disc

    for u in range(n_units):
        if len(unit_disc_rules[u]) < 2 or not unit_st_rule_disc[u]:
            continue
        if unit_has_bundle[u]:
            return False
        tot_ub = unit_ns_max[u] + sum(unit_st_rule_disc[u].values())
        if tot_ub >= cart.units[u].unit_price_minor:
            return False
        pct_map = unit_st_pct_bps[u]
        if pct_map:
            min_rem = cart.units[u].unit_price_minor - tot_ub
            min_step = min(
                (min_rem * (-val) + 5000) // 10_000 if val < 0 else val
                for val in unit_rule_min_sav[u].values()
            )
            if min_step <= 0:
                return False
            cur = min_step
            for bps in sorted(pct_map.values(), reverse=True):
                cur = cur - (cur * bps + 9999) // 10_000
                if cur <= 0:
                    return False

    return True


def _local_greedy_incumbent(
    local_cart: _LocalCart,
    candidates: tuple[PromotionCandidate, ...],
    replay_fn: Callable[
        [_LocalCart, list[PromotionCandidate]], tuple[tuple[PromotionCandidate, ...], int]
    ],
) -> tuple[tuple[PromotionCandidate, ...], int]:
    ordered = sorted(
        candidates,
        key=lambda c: (
            -c.saving_minor,
            c.application_tier,
            -c.rule.priority,
            c.rule.rule_id,
            c.unit_indices,
            c.reward_unit_indices,
        ),
    )
    state = SearchState.from_cart(local_cart)  # type: ignore[arg-type]
    chosen: list[PromotionCandidate] = []
    for cand in ordered:
        if state.try_push(cand):
            chosen.append(cand)
    return replay_fn(local_cart, chosen)


def _solve_order_by_excl_mask(
    ord_cands: Sequence[PromotionCandidate],
    excl_to_idx: dict[str, int],
) -> dict[int, tuple[int, tuple[object, ...], tuple[PromotionCandidate, ...]]]:
    """Compute exact optimal order selection for every exclusivity bitmask."""
    ungrouped: list[PromotionCandidate] = []
    by_excl: dict[str, list[PromotionCandidate]] = defaultdict(list)

    for oc in ord_cands:
        g = oc.rule.exclusivity_group
        if g is None:
            ungrouped.append(oc)
        else:
            by_excl[g].append(oc)

    # Because safe_global_order_margin guarantees thresholds pass and no saturation occurs,
    # every ungrouped positive FixedReward order candidate is strictly beneficial.
    base_saving = 0
    base_cands: list[PromotionCandidate] = []
    for oc in ungrouped:
        assert isinstance(oc.rule.reward, FixedReward)
        base_saving += oc.rule.reward.amount_minor
        base_cands.append(oc)
    base_sel = tuple(sorted(base_cands, key=candidate_canonical_key))
    base_kt = tuple(candidate_canonical_key(c) for c in base_sel)

    dp: dict[int, tuple[int, tuple[object, ...], tuple[PromotionCandidate, ...]]] = {
        0: (base_saving, base_kt, base_sel)
    }

    for g_name, g_cands in by_excl.items():
        # Within each order exclusivity group, at most one winner can apply;
        # fixed amounts + threshold safety make the single max-saving canonical winner dominant.
        best_in_g = min(
            g_cands,
            key=lambda c: (
                -(
                    c.rule.reward.amount_minor
                    if isinstance(c.rule.reward, FixedReward)
                    else 0
                ),
                candidate_canonical_key(c),
            ),
        )
        assert isinstance(best_in_g.rule.reward, FixedReward)
        g_sav = best_in_g.rule.reward.amount_minor
        g_bit = 1 << excl_to_idx[g_name]

        nxt = dict(dp)
        for m, (s, _kt, sel) in dp.items():
            nm = m | g_bit
            ns = s + g_sav
            nsel = tuple(sorted(sel + (best_in_g,), key=candidate_canonical_key))
            nkt = tuple(candidate_canonical_key(c) for c in nsel)
            cur = nxt.get(nm)
            if cur is None or (-ns, nkt) < (-cur[0], cur[1]):
                nxt[nm] = (ns, nkt, nsel)
        dp = nxt

    return dp


def _solve_small_local_dfs(
    local_cart: _LocalCart,
    candidates: list[PromotionCandidate],
    canon_by_cid: dict[str, object],
) -> tuple[int, tuple[PromotionCandidate, ...], int]:
    """Exact small-component DFS using SearchState directly (avoids SearchPlan build overhead)."""
    ordered = sorted(
        candidates,
        key=lambda c: (0 if not c.rule.stackable else 1, canon_by_cid[c.candidate_id]),
    )
    n = len(ordered)
    suffix_ub = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix_ub[i] = suffix_ub[i + 1] + ordered[i].saving_minor

    canon_ordered = [canon_by_cid[c.candidate_id] for c in ordered]
    state = SearchState.from_cart(local_cart)  # type: ignore[arg-type]
    best_pay = state.rem_subtotal
    best_sel: tuple[PromotionCandidate, ...] = ()
    best_k: tuple[object, ...] = ()
    chosen: list[tuple[object, PromotionCandidate]] = []
    nodes = 0

    def _dfs(idx: int) -> None:
        nonlocal best_pay, best_sel, best_k, nodes
        nodes += 1
        cur_pay = state.rem_subtotal
        if cur_pay - suffix_ub[idx] > best_pay:
            return
        if idx == n:
            if not chosen:
                return
            sorted_chosen = sorted(chosen, key=lambda x: x[0])
            kk = tuple(p[0] for p in sorted_chosen)
            if cur_pay < best_pay or (cur_pay == best_pay and kk < best_k):
                best_pay = cur_pay
                best_k = kk
                best_sel = tuple(p[1] for p in sorted_chosen)
            return

        cand = ordered[idx]
        if state.try_push(cand):
            chosen.append((canon_ordered[idx], cand))
            _dfs(idx + 1)
            chosen.pop()
            state.pop()

        if cur_pay - suffix_ub[idx + 1] <= best_pay:
            _dfs(idx + 1)

    _dfs(0)
    return best_pay, best_sel, nodes


def try_solve_decomposed(
    *,
    cart: Cart,
    cand_gen: CandidateGenerationResult,
    plan: SearchPlan,
    baseline_payable: int,
    baseline_candidates: tuple[PromotionCandidate, ...],
    max_nodes: int,
    deadline_perf: float | None,
    run_bnb_fn: BnBRunner,
    replay_fn: Callable[..., tuple[tuple[PromotionCandidate, ...], int]],
) -> DecomposedSolveResult:
    """Solve via exclusivity-conditioned connected components when all preconditions hold."""
    if not can_use_decomposition(
        cart=cart,
        cand_gen=cand_gen,
        plan=plan,
        max_nodes=max_nodes,
    ):
        return DecomposedSolveResult(
            executed=False,
            best_payable_minor=baseline_payable,
            best_candidates=baseline_candidates,
            nodes_explored=0,
            pruned_branches=0,
            budget_exhausted=False,
            abort_node_lb=None,
        )

    unit_cands = [c for c in cand_gen.candidates if c.scope != "order"]
    ord_cands = [c for c in cand_gen.candidates if c.scope == "order"]

    # Union-Find over shared physical unit_index and shared rule_id (excluding exclusivity edges).
    n_u_cands = len(unit_cands)
    parent = list(range(n_u_cands))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[ra] = rb

    by_unit: dict[int, list[int]] = defaultdict(list)
    by_rule: dict[str, list[int]] = defaultdict(list)
    for i, c in enumerate(unit_cands):
        for u in c.unit_indices:
            by_unit[u].append(i)
        by_rule[c.rule.rule_id].append(i)

    for bucket_map in (by_unit, by_rule):
        for grp_indices in bucket_map.values():
            root = grp_indices[0]
            for j in range(1, len(grp_indices)):
                _union(root, grp_indices[j])

    comp_map: dict[int, list[PromotionCandidate]] = defaultdict(list)
    for i, c in enumerate(unit_cands):
        comp_map[_find(i)].append(c)

    components = list(comp_map.values())
    largest_comp = max((len(comp) for comp in components), default=0)

    excl_to_idx = plan.excl_to_idx
    canon_by_cid = {
        c.candidate_id: candidate_canonical_key(c) for c in cand_gen.candidates
    }
    total_nodes = 0
    total_pruned = 0

    # DP table: excl_mask -> (total_unit_saving, tuple_of_(canon_key, orig_cand))
    dp: dict[
        int, tuple[int, tuple[tuple[object, PromotionCandidate], ...]]
    ] = {0: (0, ())}

    for comp_cands in components:
        if (deadline_perf is not None and time.perf_counter() >= deadline_perf) or (
            total_nodes >= max_nodes
        ):
            root_lb = compute_subtree_lower_bound(
                SearchState.from_cart(cart), plan.groups, 0, plan=plan
            )
            return DecomposedSolveResult(
                executed=True,
                best_payable_minor=baseline_payable,
                best_candidates=baseline_candidates,
                nodes_explored=total_nodes,
                pruned_branches=total_pruned,
                budget_exhausted=True,
                abort_node_lb=min(baseline_payable, root_lb),
                num_components=len(components),
                largest_component_size=largest_comp,
            )

        # Remap component candidates to compact local units 0 .. u_m - 1
        global_units = sorted({u for c in comp_cands for u in c.unit_indices})
        g2l = {g: l for l, g in enumerate(global_units)}
        local_cart = _LocalCart(
            units=tuple(_LocalUnit(cart.units[g].unit_price_minor) for g in global_units)
        )
        local_subtotal = sum(cart.units[g].unit_price_minor for g in global_units)
        orig_by_cid: dict[str, PromotionCandidate] = {}
        local_cands: list[PromotionCandidate] = []
        comp_excl_names_set: set[str] = set()
        for orig in comp_cands:
            orig_by_cid[orig.candidate_id] = orig
            local_cands.append(_remap_candidate_to_local(orig, g2l))
            if orig.rule.exclusivity_group is not None:
                comp_excl_names_set.add(orig.rule.exclusivity_group)

        comp_excl_names = sorted(comp_excl_names_set)
        k_sub = len(comp_excl_names)
        comp_excl_idx = {name: j for j, name in enumerate(comp_excl_names)}
        local_cand_subbit = [
            (
                1 << comp_excl_idx[lc.rule.exclusivity_group]
                if lc.rule.exclusivity_group is not None
                else 0
            )
            for lc in local_cands
        ]

        best_by_mask: dict[
            int, tuple[int, tuple[tuple[object, PromotionCandidate], ...]]
        ] = {}
        if k_sub == 0:
            submask_iter: tuple[int, ...] = (0,)
        else:
            # Solve supersets first (top-down) to prune dominated submasks in O(1)
            submask_iter = tuple(
                sorted(
                    range(1 << k_sub),
                    key=lambda m: (-m.bit_count(), -m),
                )
            )
            best_by_mask[0] = (0, ())

        solved_from: list[tuple[int, int]] = []  # (allowed_submask, used_submask)

        for allow_bits in submask_iter:
            if any(
                (allow_bits & m_hi) == allow_bits and (u_bits & allow_bits) == u_bits
                for m_hi, u_bits in solved_from
            ):
                continue

            if k_sub == 0:
                filtered_list = local_cands
            else:
                filtered_list = [
                    lc
                    for lc, cbit in zip(local_cands, local_cand_subbit)
                    if cbit == 0 or (allow_bits & cbit) != 0
                ]

            if not filtered_list:
                solved_from.append((allow_bits, 0))
                continue

            # Fast path for singleton candidate sets (positive saving always beats empty)
            if len(filtered_list) == 1 and not filtered_list[0].required_prior_tiers:
                lc0 = filtered_list[0]
                orig0 = orig_by_cid[lc0.candidate_id]
                sav0 = lc0.saving_minor
                g_name0 = orig0.rule.exclusivity_group
                used_mask0 = 1 << excl_to_idx[g_name0] if g_name0 is not None else 0
                u_bits0 = 1 << comp_excl_idx[g_name0] if g_name0 is not None else 0
                pair0 = ((canon_by_cid[orig0.candidate_id], orig0),)
                cur0 = best_by_mask.get(used_mask0)
                if (
                    cur0 is None
                    or sav0 > cur0[0]
                    or (sav0 == cur0[0] and (pair0[0][0],) < tuple(p[0] for p in cur0[1]))
                ):
                    best_by_mask[used_mask0] = (sav0, pair0)
                solved_from.append((allow_bits, u_bits0))
                total_nodes += 1
                continue

            rem_node_budget = max_nodes - total_nodes
            if rem_node_budget <= 0 or (
                deadline_perf is not None and time.perf_counter() >= deadline_perf
            ):
                root_lb = compute_subtree_lower_bound(
                    SearchState.from_cart(cart), plan.groups, 0, plan=plan
                )
                return DecomposedSolveResult(
                    executed=True,
                    best_payable_minor=baseline_payable,
                    best_candidates=baseline_candidates,
                    nodes_explored=total_nodes,
                    pruned_branches=total_pruned,
                    budget_exhausted=True,
                    abort_node_lb=min(baseline_payable, root_lb),
                    num_components=len(components),
                    largest_component_size=largest_comp,
                )

            if len(filtered_list) <= 6 and rem_node_budget >= 128:
                pay, local_sel, c_nodes = _solve_small_local_dfs(
                    local_cart, filtered_list, canon_by_cid
                )
                total_nodes += c_nodes
            else:
                filtered_tup = tuple(filtered_list)
                init_sel, init_pay = _local_greedy_incumbent(
                    local_cart, filtered_tup, replay_fn
                )
                init_score: ScoreKey = compute_score_key(init_pay, init_sel)
                pay, local_sel, c_nodes, c_pruned, c_exh, _c_lb, _c_front = run_bnb_fn(
                    cart=local_cart,
                    candidates=filtered_tup,
                    init_payable=init_pay,
                    init_candidates=init_sel,
                    init_score=init_score,
                    max_nodes=rem_node_budget,
                    deadline_perf=deadline_perf,
                )
                total_nodes += c_nodes
                total_pruned += c_pruned

                if c_exh:
                    root_lb = compute_subtree_lower_bound(
                        SearchState.from_cart(cart), plan.groups, 0, plan=plan
                    )
                    return DecomposedSolveResult(
                        executed=True,
                        best_payable_minor=baseline_payable,
                        best_candidates=baseline_candidates,
                        nodes_explored=total_nodes,
                        pruned_branches=total_pruned,
                        budget_exhausted=True,
                        abort_node_lb=min(baseline_payable, root_lb),
                        num_components=len(components),
                        largest_component_size=largest_comp,
                    )

            pairs_list: list[tuple[object, PromotionCandidate]] = []
            used_mask = 0
            u_bits = 0
            for lc in local_sel:
                orig_c = orig_by_cid[lc.candidate_id]
                pairs_list.append((canon_by_cid[orig_c.candidate_id], orig_c))
                g_name = orig_c.rule.exclusivity_group
                if g_name is not None:
                    used_mask |= 1 << excl_to_idx[g_name]
                    u_bits |= 1 << comp_excl_idx[g_name]
            pairs_list.sort(key=lambda x: x[0])
            pairs_tup = tuple(pairs_list)

            sav = local_subtotal - pay
            cur = best_by_mask.get(used_mask)
            if (
                cur is None
                or sav > cur[0]
                or (
                    sav == cur[0]
                    and tuple(p[0] for p in pairs_tup) < tuple(p[0] for p in cur[1])
                )
            ):
                best_by_mask[used_mask] = (sav, pairs_tup)
            solved_from.append((allow_bits, u_bits))

        # Subset-disjoint DP merge across component masks
        if len(best_by_mask) == 1 and 0 in best_by_mask:
            s2, pairs2 = best_by_mask[0]
            if s2 > 0 or pairs2:
                dp = {
                    m1: (s1 + s2, tuple(sorted(pairs1 + pairs2, key=lambda x: x[0])))
                    for m1, (s1, pairs1) in dp.items()
                }
        else:
            new_dp: dict[
                int, tuple[int, tuple[tuple[object, PromotionCandidate], ...]]
            ] = {}
            for m1, (s1, pairs1) in dp.items():
                for m2, (s2, pairs2) in best_by_mask.items():
                    if (m1 & m2) != 0:
                        continue
                    nm = m1 | m2
                    ns = s1 + s2
                    prev = new_dp.get(nm)
                    if prev is not None and ns < prev[0]:
                        continue
                    npairs = tuple(sorted(pairs1 + pairs2, key=lambda x: x[0]))
                    if (
                        prev is None
                        or ns > prev[0]
                        or tuple(p[0] for p in npairs) < tuple(p[0] for p in prev[1])
                    ):
                        new_dp[nm] = (ns, npairs)
            dp = new_dp

    # Fold order-level DP states
    if ord_cands:
        best_ord = _solve_order_by_excl_mask(ord_cands, excl_to_idx)
        best_tuple: tuple[
            int, tuple[object, ...], tuple[PromotionCandidate, ...]
        ] | None = None
        for m1, (s1, pairs1) in dp.items():
            for m2, (s2, _k2, sel2) in best_ord.items():
                if (m1 & m2) != 0:
                    continue
                ns = s1 + s2
                if best_tuple is not None and ns < best_tuple[0]:
                    continue
                merged_pairs = sorted(
                    (*pairs1, *((canon_by_cid[c.candidate_id], c) for c in sel2)),
                    key=lambda x: x[0],
                )
                nk = tuple(p[0] for p in merged_pairs)
                if best_tuple is None or ns > best_tuple[0] or nk < best_tuple[1]:
                    best_tuple = (ns, nk, tuple(p[1] for p in merged_pairs))
        assert best_tuple is not None
        best_payable = cart.subtotal_minor - best_tuple[0]
        best_candidates = best_tuple[2]
    else:
        win_s = -1
        win_k: tuple[object, ...] = ()
        win_cands: tuple[PromotionCandidate, ...] = ()
        for s_val, pairs_val in dp.values():
            if s_val < win_s:
                continue
            k_val = tuple(p[0] for p in pairs_val)
            if s_val > win_s or k_val < win_k:
                win_s = s_val
                win_k = k_val
                win_cands = tuple(p[1] for p in pairs_val)
        best_payable = cart.subtotal_minor - win_s
        best_candidates = win_cands

    return DecomposedSolveResult(
        executed=True,
        best_payable_minor=best_payable,
        best_candidates=best_candidates,
        nodes_explored=total_nodes,
        pruned_branches=total_pruned,
        budget_exhausted=False,
        abort_node_lb=best_payable,
        num_components=len(components),
        largest_component_size=largest_comp,
    )
