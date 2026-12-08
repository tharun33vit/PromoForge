# PromoForge — Architecture Overview

> **Status:** Phase 2 Verified (Promotion Evaluation Engine). Phases 3–6 modules remain planned.

## Layering & Boundaries

1. **API Layer (`backend/app/api/`)** *(Active: `/api/v1/health`; Pricing/Rules/Redemption routes planned: Phase 5)*
   - Thin FastAPI route handlers, request/response schemas, centralized exception mapping.
2. **Core & Configuration (`backend/app/core/`)** *(Active: `config.py`, `exceptions.py`)*
   - Environment-driven settings (`pydantic-settings`) and typed domain/financial exception hierarchy.
3. **Domain Models (`backend/app/domain/`)** *(Active — Phase 1 Verified)*
   - `cart.py`: `Cart`, `CartItem`, `CartUnit`, `CustomerContext` with deterministic unique `unit_id` expansion (`{line_id}:{unit_index}:{sku}`).
   - `promotions.py`: Discriminated Pydantic schemas for all 6 Aptos P3 promotion variants (`percentage`, `fixed`, `buy_x_get_y`, `bundle_price`, `order_spend_threshold`, `nth_visit`), `CustomerEligibility`, `ValidityWindow`, `RuleSetSnapshot`.
   - `pricing.py`: `PricingQuoteResult`, `PricingTrace`, `AppliedPromotion`, `RejectedPromotion`, `RejectionReason`, `LinePricingBreakdown`, `UnitPricingAllocation`, `OptimizationMetadata`.
4. **Financial Foundation (`backend/app/financial/`)** *(Active — Phase 1 Verified)*
   - `money.py`, `allocator.py`, `refunds.py`: Integer minor units, largest-remainder allocation (`ties to last line`), preserved partial-return refunds.
5. **Promotion Evaluation Engine (`backend/app/engine/`)** *(Active — Phase 2 Verified; Phase 3 optimizer planned)*
   - `rule_index.py`: `CompiledRuleIndex` compiling `RuleSetSnapshot` into SKU/category/order buckets sorted by `(-priority, rule_id)`.
   - `eligibility.py`: Rule-level preconditions (active flag, UTC validity window, 30-day limit, Nth visit, raw spend threshold).
   - `candidate_generator.py`: Streaming bounded candidate generation (`MAX_CANDIDATES_PER_RULE=1024`, `MAX_TOTAL_CANDIDATES=4096`), `compute_max_bxgy_applications()` (`G_only`-first witness), exact tier price-multiset predicate (`slot_prices_m`), `required_prior_tiers`, `required_prior_reward_mask`, and equivalence-deduplicated bundle generation.
   - `compatibility.py`: Order-independent compatibility truth-table enforcement (`check_pairwise_compatibility`, `can_add_candidate`, `is_valid_candidate_set`).
   - `evaluator.py`: Shared `materialize_pricing_result()` and deterministic Phase 2 baseline `evaluate_baseline()`.
   - **Zero dependency** on FastAPI, SQLAlchemy, or HTTP across `domain/`, `financial/`, and `engine/`.
6. **Persistence, Versioning & Redemptions (`backend/app/db/`, `versioning/`, `redemptions/`)** *(Active: `db/session.py`; Models/Migrations planned: Phase 4)*
   - PostgreSQL 16 via SQLAlchemy 2.0 and Alembic.
7. **Verification Harness (`harness/`)** *(Active: `README.md`, `benchmarks/phase2_benchmark.py`; Golden pack/Solver/Concurrency/Load planned: Phases 3–7)*
   - Strictly isolated from `backend/app/`.
8. **Frontend (`frontend/`)** *(Active: Phase 0 shell; Full dashboard planned: Phase 6)*
   - React 18 + TypeScript + Vite + Tailwind CSS.

## Phase 3 — Best-Price Optimization Engine

### Engine Modules (`backend/app/engine/`)
- `search_state.py`: Ordered `Phase A (NS unit) -> Phase B (ST unit) -> Phase C (Order)` decision grouping (`build_decision_groups`), `FastCandidateMeta` scalar pre-extraction, canonical tie-breaking (`candidate_canonical_key`, `compute_score_key`), and reversible `SearchState` (`try_push` / `pop`).
- `lower_bound.py`: Admissible subtree lower-bound evaluator (`compute_subtree_lower_bound`, `compute_lower_bound_breakdown`) combining per-unit `ns_cap`/`st_cap` bounds with Case 1/Case 2 non-stackable order disjunction and unclaimed exclusivity-group decomposition.
- `optimizer.py`: Deterministic Branch-and-Bound solver (`optimize_pricing`, `SearchBudget`, `FrontierFrame`, `OptimizationResult`, `compute_greedy_incumbent`) with strict `lb > best_payable` pruning, forced-skip group advancement, Phase C equal-saving order dominance, exact global lower bound & optimality gap computation on budget exhaustion, and `WORSE_TOTAL` vs conflict/ineligibility trace classification.
- `decomposed_solver.py`: Guarded **Exclusivity-Conditioned Connected Component Decomposition** (`can_use_decomposition`, `try_solve_decomposed`, `_solve_small_local_dfs`, `_solve_order_by_excl_mask`) partitioning non-order candidates over `(unit_index, rule_id)` with compact local unit remapping, top-down superset dominance pruning across component exclusivity masks, `2^K` subset-disjoint DP merging (`K <= 6`), and guarded order-level folding when safe order-margin and non-absorption preconditions hold.

### Verification & Benchmark Harness (`harness/`)
- `harness/reference_solver/brute_force.py`: Isolated $2^{|C|}$ exhaustive enumerator (`|C| <= 14`) sharing zero engine compatibility/evaluation code.
- `harness/golden_carts/pack_40.py`: Deterministic 40-cart golden suite (`G01`–`G40`).
- `harness/benchmarks/phase3_benchmark.py`: Multi-stage latency profiler across sparse, 25 ms bounded stress, dense, BXGY, bundle-chain, greedy-trap, and budget-exhaustion workloads.
