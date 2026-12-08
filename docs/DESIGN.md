# PromoForge — Design Document

> **Target Length:** 1–2 pages (concise engineering summary per Aptos P3 guidelines).
> **Status:** Updated through Phase 2 (Promotion Evaluation Engine verified). Sections marked *[Planned]* will be finalized in Phases 3–5.

## 1. Problem Understanding & The Hard Core

PromoForge prices shopping carts across a 50-branch chain and online ordering under marketing-authored JSON promotion rules. The hard core consists of four coupled challenges:
1. **Combinatorial Best-Price Stacking:** Greedy selection fails on adversarial carts (e.g., Buy-X-Get-Y vs. item percentage discounts sharing unit-use constraints).
2. **Low-Latency In-Memory Evaluation:** Pricing must not block on the database (target: p95 < 50 ms for 30-line carts, 500 rules, 200 req/s).
3. **Atomic Rule Versioning & Replay:** Publishing a new rule set must be atomic across replicas; historical quotes must replay identically under their original version.
4. **Financial Precision & Concurrent Redemption:** Order-level discounts must spread across lines with exact integer conservation (largest remainder) for partial returns, and once-per-30-days customer limits must hold under concurrent requests across replicas without turning read-only quotes into mutating operations.

## 2. Assumptions & Financial Semantics (Phases 1–2 Verified)

- **Integer Minor Units:** All monetary values use Python `int` minor units with explicit 3-letter currency codes (`bool` and `float` rejected).
- **Percentage Rounding:** Integer basis points (`1..10,000 bps`) with `ROUND_HALF_UP`: `(amount_minor * percent_bps + 5000) // 10000`, clamped to `[0, amount_minor]`.
- **Cart-Unit Identity:** Cart lines expand deterministically into `CartUnit`s with `unit_id = "{line_id}:{unit_index}:{sku}"`.
- **Fixed Item/Category Rule Granularity (Engineering Assumption):** `FixedDiscountRule` applies `amount_minor` per eligible unit, capped at `unit_price_minor`.
- **Stackable Composition & Order Threshold Base (Engineering Assumptions):** Non-stackable rules conflict when overlapping on units (`applies_to_whole_order` for order-level rules). Stackable rules (`stackable=True`) compose sequentially in `(-priority, rule_id)` order against remaining payable amounts, clamped `>= 0`. Order spend thresholds check remaining post-unit-discount subtotal during materialization.
- **BXGY Cheapest-Free & Tiering (Engineering Assumption):** Reward eligibility at tier $m$ requires `sorted_prices(G) == slot_prices_m`, `required_prior_tiers = (1..m-1)`, and `required_prior_reward_mask` satisfied strictly by earlier applications of the same rule; overlapping buy/get pools enforce `price(b) >= max(price(G))` only for $b \in B \cap \text{get\_pool}$.
- **Exact Discount Allocation & Partial Returns:** Largest-remainder (Hamilton) allocation breaks ties to the last line; refunds use preserved unit/line paid amounts from the original quote.

## 3. Component Architecture

- Implemented (Phases 1–2): `app/core/exceptions.py`, `app/domain/{cart,promotions,pricing}.py`, `app/financial/{money,allocator,refunds}.py`, `app/engine/{rule_index,eligibility,candidate_generator,compatibility,evaluator}.py` — pure, HTTP- and DB-independent modules.
- *[Planned Phases 3–5: `app/engine/optimizer.py` (branch-and-bound), `app/versioning/`, `app/redemptions/`, API routes.]*

## 4. Data Model

- *[Planned PostgreSQL schema: `rule_sets`, `rule_set_versions`, `quotes`, `redemptions` — Phase 4]*

## 5. Core Algorithm

- **Phase 2 (Verified):** `CompiledRuleIndex` indexes rules in memory by SKU/category/order sorted by `(-priority, rule_id)`. `compute_max_bxgy_applications()` determines $K_{\text{feasible}}$ via a $G_{\text{only}}$-first witness without pruning equal-price candidate alternatives. Streaming generators enumerate unit, BXGY, bundle (deduplicated by sorted `unit_indices`), and order candidates with early-stop bounds (`1,024`/rule, `4,096`/eval) propagating `is_search_space_complete`. `evaluate_baseline()` executes a deterministic tier-aware baseline pass (not globally optimal).
- *[Planned Phase 3: Branch-and-Bound optimal search over `PromotionCandidate`s with valid upper-bound pruning and deterministic `WORSE_TOTAL` trace reporting.]*

## 6. Consistency & Concurrency Model

- **Quoting:** Read-only against an immutable in-memory `CompiledRuleIndex` snapshot.
- **Publishing & Redemption:** *[Planned Phase 4]*

## 7. Failure Modes & Handling

- Invalid inputs raise typed `PromoForgeError` subclasses. Candidate-cap truncation sets `is_search_space_complete = False` and prohibits any optimality claim.
- *[Planned Phases 3–5: search budget exhaustion fallback, mid-load version switch isolation, concurrent redemption conflict handling.]*

## 8. Trade-offs & Deliberate Omissions

- **Modular Monolith over Microservices / No Redis:** Avoids network hops within the 50 ms p95 budget.
- **Phase 2 Benchmark Observation:** After replacing the $O(S^2)$ compatibility check with $O(S)$ single-pass validation, caching `Cart.subtotal_minor`, and reusing pre-validated rejection objects, 3 independent runs (500 rules / 200 30-line carts on i5-6300U / Python 3.12.7) measured End-to-End Baseline `p50` = `13.14–15.20 ms` and `p95` = `18.98–79.41 ms` (steady-state `18.98–20.42 ms`, Run 1 OS/GC tail spike `79.41 ms`; aggregate mean `p95` = `39.60 ms`). Full HTTP + Phase 3 optimizer load testing will run in Phase 7.

## Phase 3 — Optimization Design, Budget Semantics & Performance Audit

### Ordering, Dominance, Pruning, and Gap Guarantees
1. **Execution-Aligned Decision Ordering (`Phase A -> Phase B -> Phase C`):** Non-stackable unit/multi-unit choices run first (`ns_unit_slot` multi-way groups & consecutive BXGY tiers), followed by stackable unit choices in canonical `rule_order`, followed by order-level choices in `rule_order`. Remaining unit prices and `rem_subtotal` decrease monotonically, preserving threshold monotonicity cleanly.
2. **Admissible Lower Bound (`LB(N) <= Payable(S)`):** Computes per-unit non-stackable maxima (`ns_cap`), per-(rule, unit) stackable maxima (`st_cap`), order threshold filtering (`threshold_minor <= rem_subtotal`), Case 1 vs Case 2 non-stackable order/unit mutual exclusion, and unclaimed exclusivity-group maxima. Pruning triggers strictly on `lb > best_payable`. Phase A reuses precomputed `unit_direct_discounts` without percentage recomputation, and forced-skip groups advance prior to LB scanning.
3. **Correctness-Preserving Dominance Pruning:** Equal-saving unconstrained `ns_unit_slot` alternatives win strictly on `ScoreKey`; unconstrained single-unit `A_NS_UNIT` / `B_ST_UNIT` choices forced-commit without `[SKIP]` only when `(st_multi_unit_mask & (1<<u)) == 0`, integer gap survival `cur_gap >= 1` holds across every remaining stackable rule on `u` (`cur_gap -= (9999 + cur_gap * bps) // 10000`), and post-unit rem floor stays strictly above `max_order_threshold` and `max_fixed_order_sum` with `not has_order_pct`.
4. **Explicit Time Budget Semantics (`max_time_ms`):** A single monotonic `time.perf_counter()` clock started at entry to `optimize_pricing()` covers `generate_candidates()` (checked every 16 rules and every 32 streamed candidates), baseline greedy + `SearchPlan` preparation, and every DFS node before incrementing `nodes_explored`. Interrupting candidate generation returns `INCOMPLETE_CANDIDATES` with `best_lower_bound_minor=None, optimality_gap_minor=None`; interrupting search after complete candidate generation returns `BUDGET_EXHAUSTED` with exact global lower bound and optimality gap. Post-search trace classification (`_classify_unselected_rules` in $O(|C|)$ bitmask time) and Pydantic `materialize_pricing_result()` (~7–13 ms p50 on 500 rules / 30 lines) are atomic finalization stages and cannot be interrupted internally, so `max_time_ms` is a soft search deadline rather than a hard end-to-end SLA guarantee on dense 600-candidate carts.
5. **Trace & Optimality Status Semantics:** Emits `OPTIMAL` (`gap=0`), `NO_PROMOTIONS`, `BUDGET_EXHAUSTED`, or `INCOMPLETE_CANDIDATES`. `WORSE_TOTAL` is emitted strictly when `optimality_status == OPTIMAL`.

### Phase 3 Benchmark Measurements (`phase3_benchmark.py`, 3 Reps, Python 3.12.7, Windows 10)
| Workload | Pooled Statuses | Run p95 Range (ms) | Pooled p50 (ms) | Pooled p95 (ms) | Stages p50 (gen / base / bnb / mat / json) | Mean Nodes |
|---|---|---:|---:|---:|---|---:|
| `adversarial_greedy_traps` (`n=50 x 3`) | `OPTIMAL: 150` | 3.63–19.48 | 2.01 | 11.25 | 0.30 / 0.11 / 0.60 / 0.43 / 0.06 | 7.9 |
| `budget_exhaustion_cap_10` (`n=40 x 3`) | `BUDGET_EXHAUSTED: 108, OPTIMAL: 12` | 3.09–4.79 | 2.30 | 3.87 | 0.48 / 0.15 / 0.76 / 0.63 / 0.07 | 9.9 |
| `bundle_heavy_chain` (`n=40 x 3`) | `OPTIMAL: 120` | 5.60–7.78 | 3.27 | 6.89 | 0.48 / 0.16 / 1.19 / 0.61 / 0.07 | 18.6 |
| `bxgy_heavy_overlap` (`n=30 x 3`) | `OPTIMAL: 90` | 13.86–25.27 | 8.55 | 22.99 | 0.64 / 0.18 / 5.55 / 0.51 / 0.06 | 148.9 |
| `dense_conflicting_6_skus` (`n=40 x 3`) | `OPTIMAL: 120` | 26.27–33.78 | 9.46 | 29.53 | 0.68 / 0.27 / 6.63 / 0.89 / 0.07 | 129.8 |
| `stress_500_rules_30_lines_25ms` (`n=25 x 3`) | `BUDGET_EXHAUSTED: 39, INCOMPLETE_CANDIDATES: 36` | 62.65–178.87 | 52.96 | 113.14 | 23.21 / 5.23 / 10.77 / 12.98 / 1.06 | 0.0 |
| `sparse_500_rules_30_lines` (`n=30 x 3`) | `OPTIMAL: 90` | 230.10–860.92 | 120.88 | 559.48 | 12.73 / 3.13 / 87.41 / 10.48 / 1.23 | 365.2 |

### Remaining Limitations
- Unbounded exact optimization (`max_time_ms=None`) on `sparse_500_rules_30_lines` (144–180 matching candidates with overlapping exclusivity groups) now proves `OPTIMAL` for 90/90 carts (up from 8/30) and cuts mean search nodes 22.3x (`8,150 -> 365.2`), but still exceeds a 50 ms p95 target on dual-core laptop hardware (`run_p95_range=[230.10, 860.92] ms`). Sub-50 ms tail compliance on 500-rule / 30-line carts requires an explicit wall-clock `max_time_ms` cap combined with reducing or deferring full Pydantic quote materialization overhead (~10–13 ms).
