# Requirements Traceability Matrix — PromoForge (Aptos P3)

> **Authority Notice:** `reference/Aptos_Problem_Statements.pdf` (Pages 1–2, 7–8) and `reference/Aptos_Candidate_Guidelines.pdf` (Pages 1–2) are the sole authoritative source of truth for Aptos requirements.

---

## 1. Classification Taxonomy

To keep mandatory deliverables distinct from engineering choices and bonus scope, all items are separated into six explicit categories:

1. **Mandatory Baseline Requirements (`P3-REQ-*`):** Explicitly required by Aptos Problem P3 (`Aptos_Problem_Statements.pdf`, pp. 7–8: Requirements, Hard Core, Worked Examples, Level 1/Level 2 Completion Levels, and Definition of Done).
2. **Common Assessment & Deliverable Requirements (`CMN-REQ-*`):** Mandatory rules and deliverables applying to all four problems (`Aptos_Problem_Statements.pdf`, p. 1; `Aptos_Candidate_Guidelines.pdf`, pp. 1–2).
3. **Evaluation Criteria (`EVAL-*`):** Common grading rubric dimensions and scoring rules (`Aptos_Problem_Statements.pdf`, p. 2; `Aptos_Candidate_Guidelines.pdf`, p. 2).
4. **Level 3 Bonus Requirements (`P3-L3-*`):** Exceptional-tier bonus capabilities defined in P3 (`Aptos_Problem_Statements.pdf`, p. 7).
5. **Proposed Implementation Choices (`IMP-*`):** Selected architecture, libraries, and engineering techniques used to satisfy the requirements.
6. **Optional Enhancements (`OPT-*`):** Value-add capabilities not required by Aptos.

---

## 2. Discrepancies Between Master Plan and Original Aptos PDFs

| # | Topic | Master Plan | Original Aptos PDF | Resolution |
|---|---|---|---|---|
| 1 | **Frontend Dashboard** | Section 11 specifies an 8-screen React/TypeScript/Vite/Tailwind/shadcn/Recharts SaaS dashboard. | P3 (pp. 7–8) and Guidelines (pp. 1–2) do **not** require a frontend UI; they require the pricing engine, API, `harness/`, tests, `docker compose up`, 1–2p design doc, and README. | Classified as **Optional Enhancement (`OPT-01`)**. Minimal shell in Phase 0; full dashboard in Phase 6 after backend & harness pass. |
| 2 | **Redis** | Section 3/6 lists Redis as optional if justified. | P3 (p. 7) says *"Pricing must not block on the database. Index or compile rules so only relevant ones are evaluated"* and *"Publishing a version is atomic across replicas"*. | Classified as **Proposed Implementation Choice (`IMP-05`)**: PostgreSQL + in-memory compiled rule-set snapshots per replica; omit Redis unless load/replica tests justify it. |
| 3 | **Problem Numbering Typo** | Refers to Problem P3 and `<FullName>_P3.zip`. | `Aptos_Problem_Statements.pdf` p. 1 numbers the list `1, 2, 1, 2` and shows `FullName_P1.zip` as an example; p. 7 explicitly labels Promotion Engine as `PROBLEM ID: P3`. | Follow p. 7 (`P3`) and Guidelines (`<FullName>_P3.zip`). |
| 4 | **Golden Pack & Harness Data** | Mentions golden tests and harness. | Common Rules (p. 1) state *"Build your own data generator, mock external services, load script, and invariant checker. Keep them in a `harness/` folder"*. P3 DoD (p. 8) specifies 40 golden carts (8 where greedy fails), 1,000x determinism, 200 old quote replays, 200 concurrent redemptions across 2 replicas. | Build all generators, 40-cart golden pack (≥8 greedy-trap carts), independent reference solver, concurrency & load scripts inside `harness/`. |
| 5 | **Level 3 Bonus Items** | Treated alongside general testing/features. | P3 (p. 7) & Rubric (p. 2) classify *"Rule simulation: what would last week's orders have cost under this draft?"* and *"Property-based tests for the exact-sum spread"* as **Level 3 · Exceptional** (up to 5 bonus points). | Classified separately as **Level 3 Bonus Requirements (`P3-L3-01`, `P3-L3-02`)**. |
| 6 | **Idempotency & Returns** | Master Plan mentions idempotent state-changing requests and `POST /returns`. | P3 explicitly requires: `GET /quotes/{id}/replay`, partial return refund calculation preserving original line-level spread, and atomic once-per-30-days customer redemption across replicas/branches. | Keep exact line-level spread + partial return refund calculation as **Mandatory (`P3-REQ-15`)**; treat `Idempotency-Key` header on redemption writes as **Optional Enhancement (`OPT-02`)**. |

---

## 3. Traceability Matrix

### 3.1 Mandatory Baseline Requirements (Aptos P3)

| Requirement ID | Requirement | Source | Classification | Planned implementation | Relevant test | Status |
|---|---|---|---|---|---|---|
| `P3-REQ-01` | Define promotion rules in JSON: percentage or fixed discount on an item or category | `Aptos_Problem_Statements.pdf`, p. 7 (Requirements, Level 1) | Mandatory Baseline | JSON schemas (`promotions.py`) + `rule_index.py`, `candidate_generator.py`, `evaluator.py` | `tests/unit/test_promotions.py`, `test_candidate_generator.py`, `test_evaluator.py` | Verified |
| `P3-REQ-02` | Support Buy X, Get Y (cheapest eligible unit free) promotion rule | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples) | Mandatory Baseline | `BuyXGetYRule` + `compute_max_bxgy_applications()` + tier reward predicate + `optimizer.py` | `tests/unit/test_candidate_generator.py`, `test_compatibility.py`, `test_golden_40.py` | Verified |
| `P3-REQ-03` | Support bundle price promotion rule | `Aptos_Problem_Statements.pdf`, p. 7 (Requirements) | Mandatory Baseline | `BundlePriceRule` + disjoint backtracking & sorted-`U` equivalence dedup + `optimizer.py` | `tests/unit/test_candidate_generator.py`, `test_golden_40.py` | Verified |
| `P3-REQ-04` | Support order-level spend threshold promotion rule | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples) | Mandatory Baseline | `OrderSpendThresholdRule` + `eligibility.py` + remaining-subtotal evaluation in `evaluator.py` | `tests/unit/test_eligibility.py`, `test_evaluator.py` | Verified |
| `P3-REQ-05` | Support Nth visit in a month promotion rule | `Aptos_Problem_Statements.pdf`, p. 7 (Requirements) | Mandatory Baseline | `NthVisitRule` + `CustomerEligibility.nth_visit_in_month` + `eligibility.py` | `tests/unit/test_eligibility.py`, `test_evaluation_properties.py` | Verified |
| `P3-REQ-06` | Support once-per-customer-per-30-days promotion restriction | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Hard Core, DoD) | Mandatory Baseline | `eligibility.py` + Phase 4A PostgreSQL `RedemptionRepository` & GiST exclusion | `test_eligibility.py`, `test_redemptions_lifecycle_and_concurrency.py` | Verified (Engine & DB; HTTP API Phase 5) |
| `P3-REQ-07` | Each cart unit can be used by only one non-stackable promotion | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples, Level 1) | Mandatory Baseline | `CartUnit` bitmasks + `compatibility.py` (`check_pairwise_compatibility`, `is_valid_candidate_set`) | `tests/unit/test_compatibility.py`, `tests/property/test_evaluation_properties.py` | Verified |
| `P3-REQ-08` | Promotions belong to exclusivity groups and have priorities | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples, Level 1) | Mandatory Baseline | `CompiledRuleIndex` priority ordering + `compatibility.py` (`exclusive_with <rule>`) | `tests/unit/test_rule_index.py`, `test_compatibility.py`, `test_evaluator.py` | Verified |
| `P3-REQ-09` | Return lowest valid total, deterministically, with clear tie-breaks (e.g. higher priority, then lower rule ID) | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples, DoD) | Mandatory Baseline | Phase 3 Branch-and-Bound + Guarded Component Decomposition (`optimizer.py`, `decomposed_solver.py`) | `test_optimizer.py` (1,000x determinism), `test_golden_40.py`, `test_optimizer_vs_bruteforce.py` | Verified |
| `P3-REQ-10` | Return explanation trace of applied rules, affected units, savings, rejected rules & reasons, and rule-set version | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples, Level 1) | Mandatory Baseline | `evaluator.py` (`materialize_pricing_result`) + `optimizer.py` (`_classify_unselected_rules` + `WORSE_TOTAL`) | `tests/unit/test_evaluator.py`, `test_optimizer.py`, `test_quote_persistence_and_replay.py` | Verified (Engine & DB; HTTP API Phase 5) |
| `P3-REQ-11` | Pass 40-cart golden pack including 8 adversarial carts where greedy selection fails | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Level 1, Worked Examples, DoD) | Mandatory Baseline | `harness/golden_carts/pack_40.py` (40 deterministic carts, 12 greedy traps) | `tests/unit/test_golden_40.py` (`40/40 PASSED`) | Verified |
| `P3-REQ-12` | Version rule sets; publishing a version is atomic across replicas; no quote mixes rules from two versions | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Level 2, DoD) | Mandatory Baseline (Level 2) | Phase 4A PostgreSQL immutable `rule_set_versions` + `rule_set_activations` (`RuleSetRepository`) | `test_schema_and_versioning.py` (DB immutability & concurrent publish); mid-load HTTP Phase 5 | In Progress (Phase 4A DB Verified; HTTP Cache/Load Phase 5) |
| `P3-REQ-13` | Every quote records its rule-set version; `GET /quotes/{id}/replay` reprices under that version and matches original total & trace | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples, DoD) | Mandatory Baseline (Level 2) | Phase 4A `pricing_quotes` + `QuoteRepository.verify_and_replay_quote()` | `test_quote_persistence_and_replay.py` (200 HTTP replay DoD Phase 5) | In Progress (Phase 4A DB Verified; HTTP Endpoint Phase 5) |
| `P3-REQ-14` | Spread order-level discounts across lines using integer minor units (largest remainder, ties to last line); line allocations sum exactly to discount | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Hard Core, Worked Examples, DoD) | Mandatory Baseline | `app/financial/allocator.py` (`allocate_discount_minor`) using largest remainder with ties to last line | `tests/unit/test_allocator.py`, `tests/property/test_financial_properties.py` | Verified |
| `P3-REQ-15` | Support partial return refund calculation preserving original line-level discount allocation | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Worked Examples) | Mandatory Baseline | `app/financial/refunds.py` (`calculate_order_return_refund`) preserving line & unit allocations | `tests/unit/test_refunds.py`, `tests/property/test_financial_properties.py` | Verified |
| `P3-REQ-16` | Enforce once-per-30-days customer limits across replicas/branches under concurrent requests (reserve on redeem, handle abandoned orders) | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Hard Core, Level 2, DoD) | Mandatory Baseline (Level 2) | Phase 4A `promotion_redemptions` (`pg_advisory_xact_lock`, GiST exclusion, `clock_timestamp()` triggers, `SKIP LOCKED` sweeper) | `test_redemptions_lifecycle_and_concurrency.py` (2-proc 200-concurrent test PASSED) | Verified (DB & 2-Proc Concurrency; HTTP Route Phase 5) |
| `P3-REQ-17` | Pricing must not block on the database; index/compile rules in memory so only relevant ones are evaluated | `Aptos_Problem_Statements.pdf`, p. 7 (Hard Core) | Mandatory Baseline | `CompiledRuleIndex` (`app/engine/rule_index.py`) indexing by SKU, category, and order rules | `tests/unit/test_rule_index.py`, `harness/benchmarks/phase2_benchmark.py` (p95 retrieval 1.11 ms) | Verified |
| `P3-REQ-18` | Target p95 under 50 ms for a 30-line cart, 500 active rules, at 200 req/s (or show profile & fix) | `Aptos_Problem_Statements.pdf`, pp. 7–8 (Requirements, Level 2, DoD) | Mandatory Baseline (Level 2) | Indexed candidate filtering + bounded optimizer + async FastAPI | `harness/benchmarks/phase2_benchmark.py` (3-run E2E baseline p50 13.1–15.2 ms, steady-state p95 19.0–20.4 ms, mean p95 39.6 ms); full load test in Phase 7 | In Progress (Phase 2 Benchmarked) |

### 3.2 Common Assessment & Deliverable Requirements

| Requirement ID | Requirement | Source | Classification | Planned implementation | Relevant test | Status |
|---|---|---|---|---|---|---|
| `CMN-REQ-01` | Build own data generator, mock external services, load script, and invariant checker in `harness/` separate from application code | `Aptos_Problem_Statements.pdf`, p. 1 (Common Rules) | Common Deliverable | Dedicated `harness/` directory at repo root (`README.md` scaffolded) | Directory structure & import isolation check | In Progress |
| `CMN-REQ-02` | Use open-source Docker images for datastores; `docker compose up` starts everything | `Aptos_Problem_Statements.pdf`, p. 1 (Common Rules, Deliverables); Guidelines, p. 1 | Common Deliverable | `docker-compose.yml` with `postgres:16-alpine` + backend + frontend | `docker compose up --build` & health/persistence checks | Verified (Phase 0 skeleton) |
| `CMN-REQ-03` | Design document (1–2 pages): assumptions, component diagram, data model, consistency model, failure modes & handling, deliberate omissions | `Aptos_Problem_Statements.pdf`, pp. 1–2; Guidelines, p. 1 | Common Deliverable | `docs/DESIGN.md` kept concise (1–2 pages) and matching actual code | Review against implemented architecture | In Progress (Skeleton) |
| `CMN-REQ-04` | Code with automated tests for the hard core (concurrency, money, ordering), not only happy path | `Aptos_Problem_Statements.pdf`, p. 1; Guidelines, p. 1 | Common Deliverable | Pytest unit, property, golden, integration, and concurrency suites | Full `pytest` + `harness/` run | In Progress (Phase 0 smoke) |
| `CMN-REQ-05` | README: how to run it, known limits, and what you would do next with another week | `Aptos_Problem_Statements.pdf`, p. 1; Guidelines, p. 1 | Common Deliverable | `README.md` with setup, test, Docker, limits, and next steps | Clean-unzip execution verification | In Progress (Skeleton) |
| `CMN-REQ-06` | Git commit history (commit regularly) & `<FullName>_P3.zip` submission inside one project folder, excluding confidential PDFs/secrets | `Aptos_Problem_Statements.pdf`, p. 1; Guidelines, pp. 1–2 | Common Rule | Git repo initialized; `.gitignore` excludes `reference/*.pdf`, `.env`, `.venv/`, caches | `git check-ignore` & clean-unzip test before submission | In Progress |

### 3.3 Evaluation Criteria

| Criterion ID | Criterion | Weight / Rule | Source | How Addressed | Status |
|---|---|---|---|---|---|
| `EVAL-01` | Architecture and design: name hard core before coding, deliberate consistency model & failure modes, diagram matches code | Weight 25 / 100 | `Aptos_Problem_Statements.pdf`, p. 2; Guidelines, p. 2 | `docs/DESIGN.md` & `docs/ARCHITECTURE.md` drafted before coding and kept aligned | In Progress |
| `EVAL-02` | Correctness of the hard core: harness invariants pass under concurrency & chaos; includes tests trying to break the design; automatic fail on broken invariant unless self-caught | Weight 30 / 100 (Auto-fail guard) | `Aptos_Problem_Statements.pdf`, p. 2; Guidelines, p. 2 | Independent brute-force solver, invariant checkers, adversarial carts, concurrency stress tests in `harness/` | Not Started |
| `EVAL-03` | Code quality and tests: clear module boundaries, small surface area, risk-targeted tests, no dead abstractions | Weight 15 / 100 | `Aptos_Problem_Statements.pdf`, p. 2; Guidelines, p. 2 | Modular monolith separating pure `pricing/` & `financial/` from FastAPI/DB adapters | In Progress |
| `EVAL-04` | Trade-offs and scoping: deliberate scope cuts with remaining risks explained; defensible choices | Weight 15 / 100 | `Aptos_Problem_Statements.pdf`, p. 2; Guidelines, p. 2 | Documented in `docs/DECISIONS.md` and `docs/DESIGN.md` | In Progress |
| `EVAL-05` | Documentation & Usability: another engineer can run and evaluate using README | Guidelines Rubric | `Aptos_Candidate_Guidelines.pdf`, p. 2 | Verified setup commands, `.env.example`, `docker compose up`, clean-unzip check | In Progress |
| `EVAL-06` | Pass bar & Level bonus: ≥ 60/100 + all Level 1 DoD; Level 2 adds up to 5 pts; any working Level 3 adds up to 5 pts (capped at 100) | Scoring Rule | `Aptos_Problem_Statements.pdf`, p. 2 | Tracked via `P3-REQ-*` (Level 1/2) and `P3-L3-*` (Level 3) | In Progress |

### 3.4 Level 3 Bonus Requirements

| Requirement ID | Requirement | Source | Classification | Planned implementation | Relevant test | Status |
|---|---|---|---|---|---|---|
| `P3-L3-01` | Rule simulation: "what would last week's orders have cost under this draft?" | `Aptos_Problem_Statements.pdf`, p. 7 (Level 3 · Exceptional) | Level 3 Bonus | Simulation service replaying historical quotes against a draft rule-set version | Integration test comparing draft vs published totals | Not Started |
| `P3-L3-02` | Property-based tests for the exact-sum discount spread | `Aptos_Problem_Statements.pdf`, p. 7 (Level 3 · Exceptional) | Level 3 Bonus | Hypothesis property tests verifying sum conservation, non-negativity, bounds, and determinism | `tests/property/test_financial_properties.py` | Verified |

### 3.5 Proposed Implementation Choices

| ID | Choice | Rationale | Phase |
|---|---|---|---|
| `IMP-01` | Python 3.12 + FastAPI + Pydantic v2 | Strong typing, async HTTP performance, schema validation | Phase 0 |
| `IMP-02` | PostgreSQL 16 + SQLAlchemy 2.0 + Alembic | ACID transactions, unique constraints for 30-day redemption safety, immutable rule snapshots | Phase 0 / 4 |
| `IMP-03` | Integer minor units (`int`) for all money | Eliminates IEEE-754 floating-point rounding errors | Phase 1 |
| `IMP-04` | Modular monolith (`pricing/`, `financial/`, `versioning/`, `redemptions/`) | Pure domain logic independent of HTTP/DB; testable and fast | Phases 0–5 |
| `IMP-05` | No Redis initially | In-memory compiled rule cache + PostgreSQL atomic version pointer avoids extra infrastructure unless load benchmarks require it | Phase 0 |

### 3.6 Optional Enhancements

| ID | Enhancement | Rationale | Phase |
|---|---|---|---|
| `OPT-01` | React 18 + TypeScript + Vite + Tailwind CSS dashboard | Interactive pricing simulator, explanation explorer, rule versions, and real metrics | Phase 0 (shell), Phase 6 (UI) |
| `OPT-02` | `Idempotency-Key` header support on redemption writes | Prevents duplicate side effects on client retries | Phases 4–5 |

## Phase 3 Traceability Additions
- **Branch-and-Bound Global Optimization & Component Decomposition (`OPT-01`, `OPT-02`, `P3-REQ-11..15`, `P3-REQ-18`):** `backend/app/engine/optimizer.py` (`optimize_pricing`), `backend/app/engine/decomposed_solver.py` (`can_use_decomposition`, `try_solve_decomposed`), `backend/app/engine/search_state.py`, `backend/app/engine/lower_bound.py`.
- **Optimality Metadata & Gap Reporting (`P3-L3-01`, `P3-L3-02`):** `OptimalityStatus` and `OptimizationMetadata` in `backend/app/domain/pricing.py` (`best_lower_bound_minor`, `optimality_gap_minor`, `elapsed_ms`).
- **Independent Reference Oracle & Differential Proof:** `harness/reference_solver/brute_force.py`, `backend/tests/property/test_optimizer_vs_bruteforce.py`, `backend/tests/unit/test_decomposed_solver.py`, `backend/tests/unit/test_lower_bound.py`, `backend/tests/unit/test_optimizer.py`.
- **Golden 40-Cart & Benchmark Verification:** `harness/golden_carts/pack_40.py`, `backend/tests/unit/test_golden_40.py`, `harness/benchmarks/phase3_benchmark.py`.

## Phase 4A Traceability Additions
- **PostgreSQL 16 Persistence & Schema (`P3-REQ-12`, `P3-REQ-13`, `P3-REQ-16`):** `backend/app/db/models.py`, `backend/migrations/env.py`, `backend/migrations/versions/20261208_0001_initial_schema.py` (composite FKs, `rule_set_versions` / `pricing_quotes` immutability triggers, `clock_timestamp()` redemption triggers, `btree_gist` exclusion constraint).
- **Repositories, Replay Integrity, & Sweeper (`P3-REQ-06`, `P3-REQ-12`, `P3-REQ-13`, `P3-REQ-16`):** `backend/app/engine/version.py`, `backend/app/db/repositories/{rule_sets,quotes,redemptions}.py`, `backend/app/db/sweeper.py`.
- **PG 16 Integration, Boundary, & 2-Process Concurrency Verification:** `backend/tests/unit/test_phase4a_boundaries.py`, `backend/tests/integration/test_{schema_and_versioning,quote_persistence_and_replay,redemptions_lifecycle_and_concurrency}.py`, `harness/concurrency/worker_redemptions.py`.
