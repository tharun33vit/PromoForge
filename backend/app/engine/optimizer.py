"""Exact deterministic Branch-and-Bound pricing optimization engine (Phase 3)."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from app.core.config import Settings
from app.domain.cart import Cart, CustomerContext
from app.domain.pricing import (
    OptimalityStatus,
    OptimizationMetadata,
    PricingQuoteResult,
    RejectedPromotion,
    RejectionReason,
)
from app.domain.promotions import (
    BuyXGetYRule,
    FixedReward,
    OrderSpendThresholdRule,
    PercentageDiscountRule,
    PercentageReward,
)
from app.engine.candidate_generator import (
    CandidateGenerationResult,
    PromotionCandidate,
    generate_candidates,
)
from app.engine.decomposed_solver import try_solve_decomposed
from app.engine.evaluator import materialize_pricing_result
from app.engine.lower_bound import compute_subtree_lower_bound
from app.engine.rule_index import CompiledRuleIndex
from app.engine.search_state import (
    SearchPlan,
    SearchState,
    build_search_plan,
    candidate_canonical_key,
    compute_score_key,
)
from app.financial.money import calculate_percentage_discount_minor


@dataclass(frozen=True, slots=True)
class SearchBudget:
    """Explicit node-count and wall-clock budget for Branch-and-Bound search."""

    max_nodes: int = 10_000
    max_time_ms: float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.max_nodes, bool) or self.max_nodes < 1:
            raise ValueError(f"max_nodes must be >= 1, got {self.max_nodes!r}")
        if self.max_time_ms is not None and self.max_time_ms <= 0.0:
            raise ValueError(
                f"max_time_ms must be > 0 when specified, got {self.max_time_ms!r}"
            )


@dataclass(slots=True)
class FrontierFrame:
    """Active DFS stack frame tracking unproven sibling lower bounds."""

    frame_lb: int
    has_unvisited_siblings: bool = True


@dataclass(frozen=True, slots=True)
class OptimizationResult:
    """Complete result from Branch-and-Bound optimization plus baseline comparison."""

    quote: PricingQuoteResult
    baseline_quote: PricingQuoteResult
    selected_candidates: tuple[PromotionCandidate, ...]
    candidate_generation: CandidateGenerationResult
    baseline_final_total_minor: int
    optimal_final_total_minor: int
    savings_over_baseline_minor: int


def _replay_canonical_execution(
    cart: Cart,
    candidates: tuple[PromotionCandidate, ...] | list[PromotionCandidate],
) -> tuple[tuple[PromotionCandidate, ...], int]:
    """Execute candidates in Phase A -> B -> C canonical order and drop 0-saving / missed thresholds."""
    state = SearchState.from_cart(cart)
    ns_u = sorted(
        (c for c in candidates if c.scope != "order" and not c.rule.stackable),
        key=candidate_canonical_key,
    )
    st_u = sorted(
        (c for c in candidates if c.scope != "order" and c.rule.stackable),
        key=candidate_canonical_key,
    )
    ord_cands = sorted(
        (c for c in candidates if c.scope == "order"),
        key=candidate_canonical_key,
    )

    kept: list[PromotionCandidate] = []
    for c in ns_u:
        if state.try_push(c):
            kept.append(c)
    for c in st_u:
        if state.try_push(c):
            kept.append(c)
    for c in ord_cands:
        if state.try_push(c):
            kept.append(c)

    kept.sort(key=candidate_canonical_key)
    return tuple(kept), state.rem_subtotal


def _greedy_phase_rank(cand: PromotionCandidate) -> int:
    """Return monotonic SearchState execution phase rank (A=0, B=1, C=2)."""
    if cand.scope == "order":
        return 2
    return 0 if not cand.rule.stackable else 1


def compute_greedy_incumbent(
    cart: Cart,
    candidates: tuple[PromotionCandidate, ...],
) -> tuple[tuple[PromotionCandidate, ...], int]:
    """Select a deterministic feasible greedy baseline subset and compute its payable."""
    ordered = sorted(
        candidates,
        key=lambda c: (
            _greedy_phase_rank(c),
            -c.saving_minor,
            c.application_tier,
            -c.rule.priority,
            c.rule.rule_id,
            c.unit_indices,
            c.reward_unit_indices,
        ),
    )
    state = SearchState.from_cart(cart)
    chosen: list[PromotionCandidate] = []
    for cand in ordered:
        if state.try_push(cand):
            chosen.append(cand)
    return _replay_canonical_execution(cart, chosen)


def _is_compatible_with_state_o1(
    cand: PromotionCandidate,
    state: SearchState,
) -> bool:
    """Exact O(1) bitmask/tier compatibility check against a fully populated SearchState."""
    rule = cand.rule
    rid = rule.rule_id

    excl = rule.exclusivity_group
    if excl is not None:
        owner = state.excl_to_rule.get(excl)
        if owner is not None and owner != rid:
            return False

    if cand.scope == "order":
        if rid in state.applied_order_rules:
            return False
        if not rule.stackable and (
            state.has_non_stackable_unit or state.has_non_stackable_order
        ):
            return False
        return True

    if not rule.stackable:
        if state.has_non_stackable_order or (state.ns_unit_mask & cand.unit_mask) != 0:
            return False

    if (state.rule_unit_masks.get(rid, 0) & cand.unit_mask) != 0:
        return False

    if isinstance(rule, BuyXGetYRule):
        if cand.application_tier != state.bxgy_tier_counts.get(rid, 0) + 1:
            return False
        req = cand.required_prior_reward_mask
        if (state.bxgy_reward_masks.get(rid, 0) & req) != req:
            return False

    return True


def _classify_unselected_rules(
    cart: Cart,
    index: CompiledRuleIndex,
    candidate_gen: CandidateGenerationResult,
    selected_candidates: tuple[PromotionCandidate, ...],
    optimality_status: OptimalityStatus,
) -> list[RejectedPromotion]:
    """Build deterministic trace rejections for all rules not selected in S* in O(|C|)."""
    pre_rejected = list(candidate_gen.rejected_rules)
    seen_rejected = {r.rule for r in pre_rejected}
    applied_rule_ids = {c.rule.rule_id for c in selected_candidates}

    cands_by_rule: dict[str, list[PromotionCandidate]] = {}
    for c in candidate_gen.candidates:
        cands_by_rule.setdefault(c.rule.rule_id, []).append(c)

    excl_winner: dict[str, str] = {}
    for c in sorted(selected_candidates, key=candidate_canonical_key):
        g = c.rule.exclusivity_group
        if g is not None and g not in excl_winner:
            excl_winner[g] = c.rule.rule_id

    unit_state = SearchState.from_cart(cart)
    ns_u = sorted(
        (c for c in selected_candidates if c.scope != "order" and not c.rule.stackable),
        key=candidate_canonical_key,
    )
    st_u = sorted(
        (c for c in selected_candidates if c.scope != "order" and c.rule.stackable),
        key=candidate_canonical_key,
    )
    ord_sel = sorted(
        (c for c in selected_candidates if c.scope == "order"),
        key=candidate_canonical_key,
    )
    for c in ns_u:
        unit_state.try_push(c)
    for c in st_u:
        unit_state.try_push(c)

    post_unit_rem_subtotal = unit_state.rem_subtotal
    ord_checkpoints: list[tuple[tuple[int, str], int]] = []
    full_state = SearchState(
        unit_rem=list(unit_state.unit_rem),
        rem_subtotal=post_unit_rem_subtotal,
        ns_unit_mask=unit_state.ns_unit_mask,
        has_non_stackable_unit=unit_state.has_non_stackable_unit,
        has_non_stackable_order=unit_state.has_non_stackable_order,
        excl_to_rule=dict(unit_state.excl_to_rule),
        rule_unit_masks=dict(unit_state.rule_unit_masks),
        applied_order_rules=set(unit_state.applied_order_rules),
        bxgy_tier_counts=dict(unit_state.bxgy_tier_counts),
        bxgy_reward_masks=dict(unit_state.bxgy_reward_masks),
    )
    for c in ord_sel:
        full_state.try_push(c)
        ord_checkpoints.append(((-c.rule.priority, c.rule.rule_id), full_state.rem_subtotal))

    is_optimal = optimality_status == OptimalityStatus.OPTIMAL

    for rule in index.rules_ordered:
        rid = rule.rule_id
        if rid in applied_rule_ids or rid in seen_rejected:
            continue

        rule_cands = cands_by_rule.get(rid, [])
        if not rule_cands:
            continue

        if rule.exclusivity_group is not None and rule.exclusivity_group in excl_winner:
            winner = excl_winner[rule.exclusivity_group]
            pre_rejected.append(
                RejectedPromotion(rule=rid, reason=f"exclusive_with {winner}")
            )
            seen_rejected.add(rid)
            continue

        if rule_cands[0].scope == "order":
            r_key = (-rule.priority, rid)
            rem_at_pos = post_unit_rem_subtotal
            for cp_key, cp_rem in ord_checkpoints:
                if cp_key < r_key:
                    rem_at_pos = cp_rem
                else:
                    break
            if isinstance(rule, OrderSpendThresholdRule) and rem_at_pos < rule.threshold_minor:
                pre_rejected.append(
                    RejectedPromotion(rule=rid, reason=RejectionReason.BELOW_THRESHOLD)
                )
                seen_rejected.add(rid)
                continue
            reward = rule.reward
            if isinstance(reward, FixedReward):
                d_ord = min(rem_at_pos, reward.amount_minor)
            elif isinstance(reward, PercentageReward):
                d_ord = calculate_percentage_discount_minor(
                    rem_at_pos, reward.percent_bps
                )
            else:  # pragma: no cover
                d_ord = 0
            if d_ord <= 0:
                pre_rejected.append(
                    RejectedPromotion(rule=rid, reason=RejectionReason.ZERO_SAVING)
                )
                seen_rejected.add(rid)
                continue
        else:
            all_zero = True
            for c in rule_cands:
                if isinstance(rule, PercentageDiscountRule):
                    sav = sum(
                        calculate_percentage_discount_minor(
                            unit_state.unit_rem[u], rule.percent_bps
                        )
                        for u in c.unit_indices
                    )
                else:
                    sav = sum(
                        min(unit_state.unit_rem[u], planned)
                        for u, planned in c.unit_direct_discounts
                    )
                if sav > 0:
                    all_zero = False
                    break
            if all_zero:
                pre_rejected.append(
                    RejectedPromotion(rule=rid, reason=RejectionReason.ZERO_SAVING)
                )
                seen_rejected.add(rid)
                continue

        if is_optimal:
            reason: str = RejectionReason.WORSE_TOTAL
        else:
            any_compat = any(
                _is_compatible_with_state_o1(c, full_state) for c in rule_cands
            )
            reason = (
                RejectionReason.BUDGET_EXHAUSTED
                if any_compat
                else RejectionReason.UNIT_CONFLICT
            )

        pre_rejected.append(RejectedPromotion(rule=rid, reason=reason))
        seen_rejected.add(rid)

    return pre_rejected


def _run_branch_and_bound(
    *,
    cart: Cart,
    candidates: tuple[PromotionCandidate, ...],
    init_payable: int,
    init_candidates: tuple[PromotionCandidate, ...],
    init_score: object,
    max_nodes: int,
    deadline_perf: float | None,
    prebuilt_plan: SearchPlan | None = None,
) -> tuple[
    int,
    tuple[PromotionCandidate, ...],
    int,
    int,
    bool,
    int | None,
    list[int],
]:
    """Execute Branch-and-Bound DFS over compiled decision groups."""
    plan: SearchPlan = (
        prebuilt_plan
        if prebuilt_plan is not None
        else build_search_plan(candidates, n_units=len(cart.units))
    )
    groups = plan.groups
    n_groups = len(groups)
    state = SearchState.from_cart(cart)

    best_payable = init_payable
    best_candidates = init_candidates
    best_score = init_score
    nodes_explored = 0
    pruned_branches = 0
    budget_exhausted = False
    abort_node_lb: int | None = None
    exhausted_frontier_lbs: list[int] = []
    frontier_stack: list[FrontierFrame] = []

    st_multi_unit_mask = plan.st_multi_unit_mask
    suffix_st_unit_mask = plan.suffix_st_unit_mask
    suffix_unit_ub = plan.suffix_unit_ub
    max_order_threshold = plan.max_order_threshold
    has_order_pct = plan.has_order_pct
    max_fixed_order_sum = plan.max_fixed_order_sum
    unit_st_chain = plan.unit_st_chain
    has_ns_order = any(
        g.has_non_stackable for g in groups if g.phase == "C_ORDER"
    )

    def _unit_gap_survives_st(
        u: int, active_idx: int, rem_after_hi: int, gap: int
    ) -> bool:
        if gap <= 0:
            return False
        rem_floor = rem_after_hi
        cur_gap = gap
        for st_gi, is_pct, val in unit_st_chain[u]:
            if st_gi <= active_idx:
                continue
            if is_pct:
                cur_gap -= (9999 + cur_gap * val) // 10_000
                if cur_gap <= 0:
                    return False
                rem_floor -= (rem_floor * val + 5000) // 10_000
            else:
                if rem_floor <= val:
                    over = rem_floor + cur_gap - val
                    if over <= 0:
                        return False
                    cur_gap = over
                    rem_floor = 0
                else:
                    rem_floor -= val
        return cur_gap >= 1

    def _has_any_compatible_option(gi: int) -> bool:
        grp = groups[gi]
        if grp.required_bxgy_rule_id is not None:
            cur_tier = state.bxgy_tier_counts.get(grp.required_bxgy_rule_id, 0)
            if grp.required_bxgy_tier != cur_tier + 1:
                return False
        if grp.unit_bit != 0 and (
            state.has_non_stackable_order or (state.ns_unit_mask & grp.unit_bit) != 0
        ):
            return False
        for fo in grp.fast_options:
            if state.can_select_fast(fo):
                return True
        return False

    def _order_sig(
        cand: PromotionCandidate, rem_sub: int
    ) -> tuple[str, bool, int, int] | None:
        if cand.scope != "order" or cand.rule.exclusivity_group is None:
            return None
        rule = cand.rule
        thresh = rule.threshold_minor if isinstance(rule, OrderSpendThresholdRule) else 0
        reward = rule.reward
        if isinstance(reward, FixedReward):
            sav = min(rem_sub, reward.amount_minor)
        elif isinstance(reward, PercentageReward):
            sav = calculate_percentage_discount_minor(rem_sub, reward.percent_bps)
        else:
            sav = 0
        return (rule.exclusivity_group, rule.stackable, sav, thresh)

    phase_c_dom: dict[tuple[str, bool, int], int] = {}

    def _dfs(group_idx: int, inherited_lb: int | None = None) -> None:
        nonlocal nodes_explored, pruned_branches, budget_exhausted, abort_node_lb
        nonlocal best_payable, best_candidates, best_score

        active_idx = group_idx
        while active_idx < n_groups and not _has_any_compatible_option(active_idx):
            active_idx += 1

        if active_idx >= n_groups:
            if nodes_explored >= max_nodes or (
                deadline_perf is not None and time.perf_counter() >= deadline_perf
            ):
                budget_exhausted = True
                abort_node_lb = state.rem_subtotal
                exhausted_frontier_lbs.extend(
                    frame.frame_lb
                    for frame in frontier_stack
                    if frame.has_unvisited_siblings
                )
                return
            nodes_explored += 1
            cur_score = compute_score_key(state.rem_subtotal, state.selected)
            if cur_score < best_score:
                best_score = cur_score
                best_payable = state.rem_subtotal
                best_candidates = tuple(
                    sorted(state.selected, key=candidate_canonical_key)
                )
            return

        # Peek whether `active_idx` is a guaranteed single-child forced-commit step;
        # only branching nodes need a fresh compute_subtree_lower_bound scan.
        grp = groups[active_idx]
        safe_order_margin = (
            not has_order_pct
            and (state.rem_subtotal - suffix_unit_ub[active_idx]) >= max_order_threshold
            and (state.rem_subtotal - suffix_unit_ub[active_idx]) > max_fixed_order_sum
        )

        # Quick check if we can skip recomputing LB on a chained forced-commit step:
        # We still recompute if inherited_lb is None OR if this node will branch.
        will_branch = True
        if inherited_lb is not None:
            if (
                grp.phase == "B_ST_UNIT"
                and len(grp.fast_options) == 1
                and grp.fast_options[0].excl_idx < 0
                and len(grp.fast_options[0].unit_indices) == 1
                and not grp.fast_options[0].is_bxgy
                and safe_order_margin
                and (st_multi_unit_mask & (1 << grp.fast_options[0].unit_indices[0])) == 0
            ):
                will_branch = False
            elif (
                grp.group_kind == "ns_unit_slot"
                and safe_order_margin
                and (state.has_non_stackable_unit or not has_ns_order)
                and (st_multi_unit_mask & grp.unit_bit) == 0
                and grp.fast_options[0].excl_idx < 0
            ):
                will_branch = False

        lb = (
            inherited_lb
            if (inherited_lb is not None and not will_branch)
            else compute_subtree_lower_bound(state, groups, active_idx, plan=plan)
        )

        if nodes_explored >= max_nodes or (
            deadline_perf is not None and time.perf_counter() >= deadline_perf
        ):
            budget_exhausted = True
            abort_node_lb = lb
            exhausted_frontier_lbs.extend(
                frame.frame_lb for frame in frontier_stack if frame.has_unvisited_siblings
            )
            return

        nodes_explored += 1

        if lb > best_payable:
            pruned_branches += 1
            return

        frame = FrontierFrame(frame_lb=lb, has_unvisited_siblings=True)
        frontier_stack.append(frame)

        # 1. Exact B_ST_UNIT forced-commit for unconstrained single-unit stackable rules
        if (
            grp.phase == "B_ST_UNIT"
            and len(grp.fast_options) == 1
            and grp.fast_options[0].excl_idx < 0
            and len(grp.fast_options[0].unit_indices) == 1
            and not grp.fast_options[0].is_bxgy
            and safe_order_margin
        ):
            u = grp.fast_options[0].unit_indices[0]
            u_bit = 1 << u
            if (st_multi_unit_mask & u_bit) == 0:
                if state.try_push(grp.options[0]):
                    d_pushed = state.undo_stack[-1].rem_subtotal_delta
                    if _unit_gap_survives_st(
                        u, active_idx, state.unit_rem[u], d_pushed
                    ):
                        frame.has_unvisited_siblings = False
                        _dfs(active_idx + 1, inherited_lb=lb)
                        state.pop()
                        if not budget_exhausted:
                            frontier_stack.pop()
                        return
                    state.pop()

        # 2. Exact A_NS_UNIT ns_unit_slot dominance & forced-commit
        if grp.group_kind == "ns_unit_slot":
            u = grp.fast_options[0].unit_indices[0]
            u_bit = grp.unit_bit
            unit_isolated_chain = (
                safe_order_margin
                and (state.has_non_stackable_unit or not has_ns_order)
                and (st_multi_unit_mask & u_bit) == 0
            )
            tried_free_best_saving: int | None = None
            forced_commit_done = False

            for idx_opt, opt in enumerate(grp.options):
                fo = grp.fast_options[idx_opt]
                if (
                    tried_free_best_saving is not None
                    and fo.saving_minor == tried_free_best_saving
                ):
                    continue
                if state.try_push(opt):
                    if fo.excl_idx < 0 and fo.saving_minor > 0:
                        if tried_free_best_saving is None:
                            tried_free_best_saving = fo.saving_minor
                        if unit_isolated_chain:
                            s_next = 0
                            for nxt_idx in range(idx_opt + 1, len(grp.fast_options)):
                                ns = grp.fast_options[nxt_idx].saving_minor
                                if ns < fo.saving_minor:
                                    s_next = ns
                                    break
                            rem_hi = state.unit_rem[u]
                            if (suffix_st_unit_mask[active_idx + 1] & u_bit) == 0 or _unit_gap_survives_st(
                                u, active_idx, rem_hi, fo.saving_minor - s_next
                            ):
                                frame.has_unvisited_siblings = False
                                forced_commit_done = True
                    _dfs(active_idx + 1, inherited_lb=lb if forced_commit_done else None)
                    state.pop()
                    if budget_exhausted:
                        return
                    if forced_commit_done:
                        frontier_stack.pop()
                        return

            frame.has_unvisited_siblings = False
            _dfs(active_idx + 1)
            if not budget_exhausted:
                frontier_stack.pop()
            return

        # 3. Standard branching (multi-unit A_NS_UNIT, non-isolated B_ST_UNIT, C_ORDER)
        dom_added_key: tuple[str, bool, int] | None = None
        dom_prev_thresh: int | None = None
        dom_skip = False
        if grp.phase == "C_ORDER" and len(grp.options) == 1:
            sig = _order_sig(grp.options[0], state.rem_subtotal)
            if sig is not None:
                d_key = (sig[0], sig[1], sig[2])
                prev_t = phase_c_dom.get(d_key)
                if prev_t is not None and prev_t <= sig[3] and sig[2] > 0:
                    dom_skip = True
                elif sig[2] > 0 and state.can_select_fast(grp.fast_options[0]):
                    dom_added_key = d_key
                    dom_prev_thresh = prev_t
                    phase_c_dom[d_key] = sig[3]

        if not dom_skip:
            for opt in grp.options:
                if state.try_push(opt):
                    _dfs(active_idx + 1)
                    state.pop()
                    if budget_exhausted:
                        if dom_added_key is not None:
                            if dom_prev_thresh is None:
                                phase_c_dom.pop(dom_added_key, None)
                            else:
                                phase_c_dom[dom_added_key] = dom_prev_thresh
                        return

        frame.has_unvisited_siblings = False
        _dfs(active_idx + 1)
        if dom_added_key is not None:
            if dom_prev_thresh is None:
                phase_c_dom.pop(dom_added_key, None)
            else:
                phase_c_dom[dom_added_key] = dom_prev_thresh
        if not budget_exhausted:
            frontier_stack.pop()

    _dfs(0)
    return (
        best_payable,
        best_candidates,
        nodes_explored,
        pruned_branches,
        budget_exhausted,
        abort_node_lb,
        exhausted_frontier_lbs,
    )


def optimize_pricing(
    cart: Cart,
    index: CompiledRuleIndex,
    customer: CustomerContext,
    evaluated_at: datetime,
    *,
    budget: SearchBudget | None = None,
    max_candidates_per_rule: int = 1024,
    max_total_candidates: int = 4096,
    enable_decomposition: bool = True,
) -> OptimizationResult:
    """Find the globally optimal valid promotion set using exact Branch-and-Bound."""
    t_start = time.perf_counter()
    active_budget = (
        budget
        if budget is not None
        else SearchBudget(max_nodes=Settings().optimizer_search_budget)
    )
    max_nodes = active_budget.max_nodes
    max_time_ms = active_budget.max_time_ms
    deadline_perf = (
        t_start + (max_time_ms / 1000.0) if max_time_ms is not None else None
    )

    cand_gen = generate_candidates(
        cart,
        index,
        customer,
        evaluated_at,
        max_candidates_per_rule=max_candidates_per_rule,
        max_total_candidates=max_total_candidates,
        deadline_perf=deadline_perf,
    )

    if not cand_gen.candidates and cand_gen.is_search_space_complete:
        elapsed = (time.perf_counter() - t_start) * 1000.0
        opt_meta = OptimizationMetadata(
            nodes_explored=0,
            candidates_considered=0,
            pruned_branches=0,
            search_budget=max_nodes,
            optimality_status=OptimalityStatus.NO_PROMOTIONS,
            best_lower_bound_minor=cart.subtotal_minor,
            optimality_gap_minor=0,
            elapsed_ms=elapsed,
        )
        quote = materialize_pricing_result(
            cart, index, (), cand_gen.rejected_rules, optimization=opt_meta
        )
        return OptimizationResult(
            quote=quote,
            baseline_quote=quote.model_copy(update={"optimization": None}),
            selected_candidates=(),
            candidate_generation=cand_gen,
            baseline_final_total_minor=quote.final_total_minor,
            optimal_final_total_minor=quote.final_total_minor,
            savings_over_baseline_minor=0,
        )

    baseline_selected, baseline_final = compute_greedy_incumbent(
        cart, cand_gen.candidates
    )
    best_payable: int = baseline_final
    best_candidates: tuple[PromotionCandidate, ...] = baseline_selected
    best_score = compute_score_key(best_payable, best_candidates)

    nodes_explored = 0
    pruned_branches = 0
    budget_exhausted = False
    abort_node_lb: int | None = None
    exhausted_frontier_lbs: list[int] = []

    skip_search = (
        not cand_gen.is_search_space_complete
        and deadline_perf is not None
        and time.perf_counter() >= deadline_perf
    )
    if skip_search:
        budget_exhausted = True
    else:
        plan = build_search_plan(cand_gen.candidates, n_units=len(cart.units))
        decomp = (
            try_solve_decomposed(
                cart=cart,
                cand_gen=cand_gen,
                plan=plan,
                baseline_payable=best_payable,
                baseline_candidates=best_candidates,
                max_nodes=max_nodes,
                deadline_perf=deadline_perf,
                run_bnb_fn=_run_branch_and_bound,
                replay_fn=_replay_canonical_execution,
            )
            if enable_decomposition
            else None
        )
        if decomp is not None and decomp.executed:
            best_payable = decomp.best_payable_minor
            best_candidates = decomp.best_candidates
            nodes_explored = decomp.nodes_explored
            pruned_branches = decomp.pruned_branches
            budget_exhausted = decomp.budget_exhausted
            abort_node_lb = decomp.abort_node_lb
            exhausted_frontier_lbs = []
        else:
            (
                best_payable,
                best_candidates,
                nodes_explored,
                pruned_branches,
                budget_exhausted,
                abort_node_lb,
                exhausted_frontier_lbs,
            ) = _run_branch_and_bound(
                cart=cart,
                candidates=cand_gen.candidates,
                init_payable=best_payable,
                init_candidates=best_candidates,
                init_score=best_score,
                max_nodes=max_nodes,
                deadline_perf=deadline_perf,
                prebuilt_plan=plan,
            )

    if not cand_gen.is_search_space_complete:
        status = OptimalityStatus.INCOMPLETE_CANDIDATES
        best_lb: int | None = None
        gap_minor: int | None = None
    elif budget_exhausted:
        status = OptimalityStatus.BUDGET_EXHAUSTED
        lb_candidates = [best_payable]
        if abort_node_lb is not None:
            lb_candidates.append(abort_node_lb)
        lb_candidates.extend(exhausted_frontier_lbs)
        global_lb = max(0, min(lb_candidates))
        best_lb = global_lb
        gap_minor = max(0, best_payable - global_lb)
    else:
        status = OptimalityStatus.OPTIMAL
        best_lb = best_payable
        gap_minor = 0

    elapsed = (time.perf_counter() - t_start) * 1000.0
    opt_meta = OptimizationMetadata(
        nodes_explored=nodes_explored,
        candidates_considered=len(cand_gen.candidates),
        pruned_branches=pruned_branches,
        search_budget=max_nodes,
        optimality_status=status,
        best_lower_bound_minor=best_lb,
        optimality_gap_minor=gap_minor,
        elapsed_ms=elapsed,
    )

    pre_rejected = _classify_unselected_rules(
        cart, index, cand_gen, best_candidates, status
    )
    quote = materialize_pricing_result(
        cart, index, best_candidates, pre_rejected, optimization=opt_meta
    )

    if best_candidates == baseline_selected and status != OptimalityStatus.OPTIMAL:
        baseline_quote = quote.model_copy(update={"optimization": None})
    else:
        baseline_rejected = _classify_unselected_rules(
            cart, index, cand_gen, baseline_selected, OptimalityStatus.BUDGET_EXHAUSTED
        )
        baseline_quote = materialize_pricing_result(
            cart, index, baseline_selected, baseline_rejected
        )

    return OptimizationResult(
        quote=quote,
        baseline_quote=baseline_quote,
        selected_candidates=best_candidates,
        candidate_generation=cand_gen,
        baseline_final_total_minor=baseline_quote.final_total_minor,
        optimal_final_total_minor=quote.final_total_minor,
        savings_over_baseline_minor=baseline_quote.final_total_minor - quote.final_total_minor,
    )
