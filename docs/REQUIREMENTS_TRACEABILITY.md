# Requirements Traceability Matrix — PromoForge (Aptos P3)

> **Authority Notice:** [reference/Aptos_Problem_Statements.pdf](../reference/Aptos_Problem_Statements.pdf) (pp. 1–2, 7–8) and [reference/Aptos_Candidate_Guidelines.pdf](../reference/Aptos_Candidate_Guidelines.pdf) (pp. 1–2) are the sole authoritative baseline for Aptos requirements.
> **Final Audit Statuses:** Reflect measured Phase 7–9 evidence (`PASS` = directly demonstrated; `PARTIAL` = implemented/partly verified; `NOT VERIFIED` = insufficient evidence / omitted bonus; `FAIL` = demonstrated miss against stated metric/gate).

---

## 1. Mandatory Baseline Requirements (Aptos P3)

| Req ID | Requirement | Implementation | Verification Evidence | Status |
|---|---|---|---|---|
| `P3-REQ-01` | JSON rules: percentage or fixed discount on item or category | `promotions.py`, `rule_index.py`, `candidate_generator.py` | `test_promotions.py`, `test_candidate_generator.py`, `test_golden_40.py` (`40/40`), Compose E2E | **PASS** |
| `P3-REQ-02` | Buy X, Get Y (cheapest eligible unit free) | `promotions.py`, `candidate_generator.py`, `optimizer.py` | `test_candidate_generator.py`, `test_golden_40.py`, `test_optimizer.py` | **PASS** |
| `P3-REQ-03` | Bundle price rule on required components | `promotions.py`, `candidate_generator.py`, `optimizer.py` | `test_candidate_generator.py`, `test_golden_40.py` | **PASS** |
| `P3-REQ-04` | Order-level spend threshold | `promotions.py`, `eligibility.py`, `evaluator.py` | `test_eligibility.py`, `test_golden_40.py`, `version_replay_200.py`, `determinism_1000.py` | **PASS** |
| `P3-REQ-05` | Nth visit in a month promotion rule | `promotions.py`, `eligibility.py` | `test_eligibility.py`, `test_evaluation_properties.py` (full backend `pytest`) | **PASS** |
| `P3-REQ-06` | Once-per-customer-per-30-days promotion restriction | `eligibility.py`, `redemptions.py` | `test_redemptions_lifecycle_and_concurrency.py`, Compose E2E | **PASS** |
| `P3-REQ-07` | Each cart unit used by at most one non-stackable rule | `cart.py`, `compatibility.py`, `search_state.py` | `test_compatibility.py`, `test_optimizer.py`, `test_golden_40.py` | **PASS** |
| `P3-REQ-08` | Exclusivity groups and priorities | `rule_index.py`, `compatibility.py`, `decomposed_solver.py` | `test_rule_index.py`, `test_optimizer.py`, `determinism_1000.py` | **PASS** |
| `P3-REQ-09` | Lowest valid total deterministically with tie-breaks (`1,000` runs) | `optimizer.py`, `decomposed_solver.py`, `search_state.py` | `test_optimizer.py` (`1,000` runs), `harness/invariants/determinism_1000.py` (`1,000/1,000` identical) | **PASS** |
| `P3-REQ-10` | Trace of applied rules, units, savings, rejected rules & reasons, version | `pricing.py`, `evaluator.py`, `optimizer.py` | `test_optimizer.py`, `test_phase5c_api_pg.py`, `determinism_1000.py`, `version_replay_200.py` | **PASS** |
| `P3-REQ-11` | Pass 40-cart golden pack (`>= 8` greedy-failure carts) | `harness/golden_carts/pack_40.py` | `backend/tests/unit/test_golden_40.py` (`40/40 PASSED`) | **PASS** |
| `P3-REQ-12` | Versioned rule sets; atomic publish; no mixed-version quote | `repositories/rule_sets.py`, `snapshot_cache.py` | `test_schema_and_versioning.py`, `harness/concurrency/version_replay_200.py` (`40 V1` + `161 V2` mid-load, `0` mixed) | **PASS** |
| `P3-REQ-13` | Quote records version; `GET /quotes/{id}/replay` reprices and matches (`200` quotes) | `repositories/quotes.py`, `api/routes/pricing.py` | `test_quote_persistence_and_replay.py`, `harness/concurrency/version_replay_200.py` (`200/200` `REPLAY_EXACT_MATCH`) | **PASS** |
| `P3-REQ-14` | Integer minor-unit discount spread (largest remainder, ties to last line, exact sum) | `app/financial/allocator.py`, `app/financial/money.py` | `test_money.py`, `test_allocator.py`, `test_financial_properties.py` (`56` tests, `900` Hypothesis examples) | **PASS** |
| `P3-REQ-15` | Partial-return refund calculation preserving original allocations | `app/financial/refunds.py` | `test_refunds.py`, `test_financial_properties.py` (`56` tests, `900` Hypothesis examples) | **PASS** |
| `P3-REQ-16` | Once-per-30-days concurrency across replicas (`200` workers -> `1` wins) & expiry | `repositories/redemptions.py`, `db/models.py`, `db/sweeper.py` | `test_redemptions_lifecycle_and_concurrency.py` (`5/5 PASSED`, 2-proc `200` workers: `1` confirmed, `199` conflict) | **PASS** |
| `P3-REQ-17` | Pricing does not block on DB; index/compile rules in memory | `rule_index.py`, `services/pricing.py`, `snapshot_cache.py` | `test_phase5b_snapshot_cache_and_services.py`, `profile_stage_breakdown.py` (cache `0.011 ms`; DB closed pre-search) | **PASS** |
| `P3-REQ-18` | Target `p95 < 50 ms` for 30-line cart, 500 rules, at `200 req/s` (or show profile & fix) | `optimizer.py`, `decomposed_solver.py`, `api/routes/pricing.py`, `backend/Dockerfile` | Pure engine: `p95 = 37.39 ms` (`PASS`). HTTP `200 RPS` (`http_200rps_load.py`): `16.9 RPS`, `p95 = 7,658.89 ms`, `c=1 p95 = 99.18 ms`; profile identifies `58 ms` sync DB commit + 1 worker (`profile_stage_breakdown.py`). | **FAIL** *(HTTP 200 RPS target missed; profile & fix documented)* |

---

## 2. Definition of Done & Common Deliverables

| Criterion | Expected | Actual Evidence | Status |
|---|---|---|---|
| `DoD-01` | All 40 golden carts pass (including `>= 8` greedy traps) | `test_golden_40.py` (`40/40 PASSED`) | **PASS** |
| `DoD-02` | Identical cart priced 1,000 times gives identical total and trace | `test_optimizer.py` + `harness/invariants/determinism_1000.py` (`1,000/1,000` identical) | **PASS** |
| `DoD-03` | Publish new version mid-load, 0 mixed quotes, 200 old quotes replay identically | `harness/concurrency/version_replay_200.py` (`0` mixed, `200/200 REPLAY_EXACT_MATCH`) | **PASS** |
| `DoD-04` | Line discount sums equal total discount in integer minor units | `56` financial tests + `900` Hypothesis examples `PASSED` | **PASS** |
| `DoD-05` | 200 concurrent 30-day redemptions across 2 replicas -> 1 succeeds | `test_two_process_200_concurrent_redemptions_exactly_one_succeeds` (`1` confirmed, `199` conflict) | **PASS** |
| `DoD-06` | Load script `p95 < 50 ms` @ 200 RPS (or profile + fix identified) | Engine `p95 = 37.39 ms` (`PASS`); HTTP `p95 = 7,658.89 ms @ 16.9 RPS` (**`FAIL`** on throughput target; `cProfile` & stage fix documented) | **FAIL** *(Target)* / **PASS** *(Profile & Fix)* |
| `CMN-01` | Separate `harness/` for generators, reference solver, concurrency, load & invariants | `harness/README.md` + populated scripts isolated from `backend/app/` | **PASS** |
| `CMN-02` | `docker compose up` starts Postgres 16 + migrations + backend + frontend | Clean-extracted ZIP Compose verification & live readiness `PASSED` | **PASS** |
| `CMN-03` | Concise 1–2 page technical design doc | `docs/TECHNICAL_DESIGN.md` updated to `<= 2` rendered Letter pages with architecture, schema, consistency, omissions | **PASS** *(verified in Phase 9 PDF render check)* |
| `CMN-04` | README covers setup, run, tests, limits, and 1-week next steps | `README.md` updated with all sections, measured HTTP bottlenecks & 1-week roadmap | **PASS** |
| `CMN-05` | GitHub commit history & clean `<FullName>_P3.zip` without PDFs/secrets | Candidate `Tharun_Kumar_P3.zip` validated; local `master` (`dc61171`) has uncommitted Phases 6–9 work and no GitHub remote configured yet | **PARTIAL** *(awaiting user commit & push approval)* |

---

## 3. Level 3 Bonus Items

| Req ID | Requirement | Implementation / Evidence | Status |
|---|---|---|---|
| `P3-L3-01` | Rule simulation ("what would last week's orders have cost under draft?") | Deliberately excluded from scope (documented in `docs/TECHNICAL_DESIGN.md`) | **NOT VERIFIED** *(Omitted)* |
| `P3-L3-02` | Property-based tests for exact-sum spread | `backend/tests/property/test_financial_properties.py` (`900` Hypothesis examples passed, `0` failures) | **PASS** |
