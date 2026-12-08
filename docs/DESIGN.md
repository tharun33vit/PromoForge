# PromoForge — Design Document

> **Target Length:** 1–2 pages (concise engineering summary per Aptos P3 guidelines).
> **Status:** Updated through Phase 4A (Phases 0–3 Pure Engine + Phase 4A PostgreSQL 16 Database Foundation verified). Phase 5 HTTP API & load testing remain.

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

- **Modular Monolith Boundaries:** `app/core/exceptions.py`, `app/domain/{cart,promotions,pricing}.py`, `app/financial/{money,allocator,refunds}.py`, `app/engine/{rule_index,eligibility,candidate_generator,compatibility,evaluator,search_state,lower_bound,optimizer,decomposed_solver,version}.py` remain 100% pure and free of HTTP/DB dependencies.
- **Persistence Layer (Phase 4A Verified):** `app/db/{models,repositories/*,sweeper,session}.py` and `migrations/versions/20261208_0001_initial_schema.py`.

## 4. Data Model (Phase 4A PostgreSQL 16 Schema Verified)

- `rule_sets`: Logical rule-set workspace (`code` unique, `VARCHAR(3)` currency, mutable `draft_rules_json`, optimistic `draft_revision`, monotonic `next_version_number`).
- `rule_set_versions`: Append-only immutable snapshots scoped by `(rule_set_id, version_number)` with `content_sha256` and PG trigger `trg_rule_set_versions_immutable` rejecting any `UPDATE`/`DELETE`.
- `rule_set_activations`: Atomic active pointer per `rule_set_id`, integrity-checked by 3-column composite FK `fk_activation_version`.
- `pricing_quotes`: Append-only persisted quotes (`trg_pricing_quotes_immutable`) recording `cart_input_json`, historical `customer_context_json`, `evaluated_at`, `engine_version`, `engine_build_id`, `optimizer_config_json`, `is_search_space_complete`, `termination_reason`, totals, lines, and trace, integrity-checked by composite FK `fk_quote_version`.
- `promotion_redemptions`: Concurrency-safe 30-day claims keyed by `(rule_set_id, customer_id, rule_id)` (persisting across rule-set versions inside one rule set, isolated across distinct rule sets) with `RESERVED -> CONFIRMED | RELEASED | EXPIRED`, generated `TSTZRANGE`, `btree_gist` `excl_redemption_30d_window`, and DB `clock_timestamp()` triggers rejecting non-NULL initial `order_id` and terminal mutations.

## 5. Core Algorithm

- **Phases 2–3 (Verified):** `CompiledRuleIndex` indexes rules in memory by SKU/category/order. Streaming generators enumerate candidates cleanly, and `optimize_pricing()` runs exact Branch-and-Bound + guarded component decomposition (`decomposed_solver.py`) with `WORSE_TOTAL` vs conflict/ineligibility trace classification.

## 6. Consistency & Concurrency Model

- **Quoting:** Read-only against an immutable in-memory `CompiledRuleIndex` snapshot paired with active `(CONFIRMED / unexpired RESERVED)` `rule_id` reads before optimization.
- **Publishing:** `SELECT ... FOR UPDATE` on `rule_sets` -> snapshot validate & compile -> insert immutable `rule_set_versions` -> atomic upsert on `rule_set_activations` + `pg_notify`.
- **Redemption & Replay:** `pg_advisory_xact_lock(hashtextextended(rule_set_id|customer_id|rule_id, 0))` + inline `clock_timestamp()` expiry + `btree_gist` exclusion guarantee strictly 1 winner across concurrent replicas; `confirm()` rolls back cleanly before expiring stale holds in a fresh transaction (`ReservationExpiredError`); `verify_and_replay_quote()` verifies `content_sha256`, requires both `engine_version` & `engine_build_id`, and refuses deterministic recomputation claims on `TIME_LIMIT` quotes.
- **Migrations & Cleanup:** `docker-compose.yml` runs one-shot `migrate` (`alembic upgrade head`) under a PG advisory lock (`migrations/env.py`); `ReservationExpirationSweeper` runs idempotent `FOR UPDATE SKIP LOCKED` batches.

## 7. Failure Modes & Handling

- Invalid inputs raise typed `PromoForgeError` subclasses. Candidate-cap truncation sets `is_search_space_complete = False` and prohibits any optimality claim.
- Search budget exhaustion returns bounded incumbent + global LB/gap; concurrent 30-day claims roll back cleanly on expiry (`ReservationExpiredError`) and serialize strictly per `(rule_set_id, customer_id, rule_id)`. Mid-load HTTP replica cache switching remains in Phase 5.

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

6. **Exclusivity-Conditioned Component Decomposition (`decomposed_solver.py`):** When `cand_gen.is_search_space_complete`, distinct exclusivity groups `K <= 6`, no `PercentageReward` or non-stackable rule in `C_ORDER`, per-order sequential threshold floor safety `(rem_floor - (max_fixed_order_sum - amt)) >= threshold_minor` and `rem_floor > max_fixed_order_sum`, and zero multi-rule unit saturation/bundle-stackable/percentage-rounding-absorption risk (guaranteeing no component has an equal-saving strict-prefix subset tie that flips global `ScoreKey`), non-order candidates partition cleanly by `(unit_index, rule_id)`. Each component remaps onto compact local unit indices `0..u_m-1`, solves reachable exclusivity submasks top-down with superset dominance pruning (plus `SearchState` mini-DFS for `|C| <= 6`), merges via `2^K` subset-disjoint DP, and folds qualifying `C_ORDER` masks with exact parity to monolithic BnB.

### Phase 3 Benchmark Measurements (`phase3_benchmark.py`, 3 Reps, Python 3.12.7, Windows 10, Skylake i5)
| Workload | Pooled Statuses | Run p95 Range (ms) | Pooled p50 (ms) | Pooled p95 (ms) | Stages p50 (gen / base / bnb / mat / json) | Mean Nodes |
|---|---|---:|---:|---:|---|---:|
| `adversarial_greedy_traps` (`n=50 x 3`) | `OPTIMAL: 150` | 1.42–1.67 | 1.06 | 1.56 | 0.17 / 0.06 / 0.30 / 0.22 / 0.03 | 11.0 |
| `budget_exhaustion_cap_10` (`n=40 x 3`) | `BUDGET_EXHAUSTED: 108, OPTIMAL: 12` | 2.05–2.83 | 1.60 | 2.64 | 0.33 / 0.11 / 0.67 / 0.39 / 0.05 | 9.9 |
| `bundle_heavy_chain` (`n=40 x 3`) | `OPTIMAL: 120` | 4.70–4.78 | 2.79 | 4.78 | 0.32 / 0.11 / 1.37 / 0.38 / 0.05 | 18.6 |
| `bxgy_heavy_overlap` (`n=30 x 3`) | `OPTIMAL: 90` | 8.45–10.12 | 4.97 | 9.65 | 0.41 / 0.12 / 3.77 / 0.33 / 0.05 | 148.9 |
| `dense_conflicting_6_skus` (`n=40 x 3`) | `OPTIMAL: 120` | 11.13–15.60 | 6.08 | 14.03 | 0.45 / 0.19 / 4.00 / 0.53 / 0.06 | 129.8 |
| `stress_500_rules_30_lines_25ms` (`n=25 x 3`) | `BUDGET_EXHAUSTED: 71, INCOMPLETE_CANDIDATES: 4` | 35.01–79.16 | 32.10 | 53.42 | 10.00 / 2.55 / 13.47 / 5.39 / 0.46 | 6.5 |
| `sparse_500_rules_30_lines` (`n=30 x 3`) | `OPTIMAL: 90` | 41.46–75.55 | 25.57 | 52.06 | 4.29 / 1.17 / 12.96 / 3.41 / 0.44 | 341.7 |

### Remaining Limitations
- Component decomposition reduces `sparse_500_rules_30_lines` (`comps=24.5`, `max_sz=36`) end-to-end pooled p50 by 4.7x (`120.88 -> 25.57 ms`) and pooled p95 by 10.7x (`559.48 -> 52.06 ms`), with Reps 2 and 3 at `41.46 ms` and `45.65 ms` p95 (90/90 `OPTIMAL`), while Rep 1 experienced a `75.55 ms` (`max=130.24 ms`) OS/GC scheduling tail spike on this dual-core Windows laptop.
- Under `stress_500_rules_30_lines_25ms` (global dense overlap across 30 lines, `mean_nodes=6.5`), Reps 2 and 3 measured `35.01 ms` and `35.64 ms` p95 (`pooled p50=32.10 ms`, `p95=53.42 ms`); non-interruptible finalization (`materialize_pricing_result` at ~5.4 ms p50 plus baseline prep and Rep 1 `gen=27.04 ms` tail) adds fixed overhead beyond the soft 25 ms search budget.
