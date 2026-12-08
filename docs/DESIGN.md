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
