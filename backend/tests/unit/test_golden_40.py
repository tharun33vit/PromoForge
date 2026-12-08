"""Parameterized verification of all 40 golden scenarios G01..G40."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app.domain.pricing import OptimalityStatus, RejectionReason
from app.domain.promotions import parse_rule_set_snapshot
from app.engine.candidate_generator import generate_candidates
from app.engine.optimizer import optimize_pricing
from app.engine.rule_index import CompiledRuleIndex

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from harness.golden_carts.pack_40 import GoldenCase, build_golden_pack_40  # noqa: E402
from harness.reference_solver.brute_force import (  # noqa: E402
    brute_force_solve,
    canonical_candidate_sort_key,
)

GOLDEN_CASES = build_golden_pack_40()


@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[c.case_id for c in GOLDEN_CASES])
def test_golden_cart_scenario(case: GoldenCase) -> None:
    """Verify exact subtotal, final payable, baseline, status, LB/gap, trace, and oracle match."""
    snapshot = parse_rule_set_snapshot(
        {"version": 1, "currency": case.cart.currency, "rules": list(case.rules)}
    )
    index = CompiledRuleIndex.from_snapshot(snapshot)
    res = optimize_pricing(
        case.cart,
        index,
        case.customer,
        case.evaluated_at,
        budget=case.budget,
        max_candidates_per_rule=case.max_candidates_per_rule,
        max_total_candidates=case.max_total_candidates,
        enable_decomposition=True,
    )
    res_mono = optimize_pricing(
        case.cart,
        index,
        case.customer,
        case.evaluated_at,
        budget=case.budget,
        max_candidates_per_rule=case.max_candidates_per_rule,
        max_total_candidates=case.max_total_candidates,
        enable_decomposition=False,
    )
    if (
        res.quote.optimization is not None
        and res.quote.optimization.optimality_status != OptimalityStatus.BUDGET_EXHAUSTED
        and case.budget is None
    ):
        assert res.optimal_final_total_minor == res_mono.optimal_final_total_minor
        assert res.selected_candidates == res_mono.selected_candidates
        assert res.quote.lines == res_mono.quote.lines
        assert res.quote.trace == res_mono.quote.trace

    q = res.quote
    assert q.original_total_minor == case.expected_subtotal_minor
    assert q.final_total_minor == case.expected_final_minor
    assert q.final_total_minor <= res.baseline_final_total_minor
    if case.expected_baseline_final_minor is not None:
        assert res.baseline_final_total_minor == case.expected_baseline_final_minor

    meta = q.optimization
    assert meta is not None
    assert meta.optimality_status == case.expected_status

    if case.expected_status == OptimalityStatus.OPTIMAL:
        assert meta.best_lower_bound_minor == q.final_total_minor
        assert meta.optimality_gap_minor == 0
    elif case.expected_status == OptimalityStatus.NO_PROMOTIONS:
        assert meta.best_lower_bound_minor == case.expected_subtotal_minor
        assert meta.optimality_gap_minor == 0
    elif case.expected_status == OptimalityStatus.INCOMPLETE_CANDIDATES:
        assert meta.best_lower_bound_minor is None
        assert meta.optimality_gap_minor is None
        assert RejectionReason.WORSE_TOTAL not in {r.reason for r in q.trace.rejected}
    elif case.expected_status == OptimalityStatus.BUDGET_EXHAUSTED:
        assert meta.best_lower_bound_minor == case.expected_lower_bound_minor
        assert meta.optimality_gap_minor == case.expected_gap_minor
        assert RejectionReason.WORSE_TOTAL not in {r.reason for r in q.trace.rejected}

    # Strict monetary & trace conservation invariants
    assert sum(line.final_minor for line in q.lines) == q.final_total_minor
    assert sum(line.total_discount_minor for line in q.lines) == q.total_discount_minor
    applied_ids = {a.rule for a in q.trace.applied}
    rejected_ids = {r.rule for r in q.trace.rejected}
    assert applied_ids.isdisjoint(rejected_ids)
    assert applied_ids | rejected_ids == {r.rule_id for r in snapshot.rules}

    # Independent 2^|C| brute-force cross-check where |C| <= 14
    if case.verify_against_bruteforce:
        gen = generate_candidates(
            case.cart,
            index,
            case.customer,
            case.evaluated_at,
            max_candidates_per_rule=case.max_candidates_per_rule,
            max_total_candidates=case.max_total_candidates,
        )
        assert len(gen.candidates) <= 14
        bf = brute_force_solve(case.cart, gen.candidates)
        assert q.final_total_minor == bf.best_payable_minor
        assert tuple(sorted(res.selected_candidates, key=canonical_candidate_sort_key)) == bf.best_candidates
