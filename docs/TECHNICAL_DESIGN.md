# PromoForge — Technical Design Document

**Assessment:** Aptos P3 Promotion & Pricing Engine | **Baseline:** Commit `dc61171` + Frontend, Docs & Harness (`Phases 6A–9`)

---

## A. System & Component Architecture

PromoForge is a **modular monolith** with strict unidirectional boundaries (`api -> services -> domain / financial / engine -> db`). Core pricing and financial packages have **zero** FastAPI or SQLAlchemy imports.

```
[Browser / Operator] -> [Nginx :5173 (SPA + /api proxy)] -> [FastAPI (/api/v1)]
   (React 18 / TS)         (try_files fallback;               | (Pydantic v2 extra="forbid",
                            404 JSON passthrough)            |  sanitized ErrorResponse)
                                                             v
                                                  [Services + CoW SnapshotCache]
                                                    | 1. Pin 1 immutable snapshot (0.011 ms)
                                                    | 2. Read 30d claims -> CLOSE DB session
                                                    v
                                             [Pure Pricing Engine (In-Memory ONLY)]
                                              |- CompiledRuleIndex + eligibility
                                              |- Guarded Decomposed Solver + Branch & Bound
                                              '- Hamilton Largest-Remainder Allocator + Refunds
                                                    | 3. Brief TX persists immutable quote
                                                    v
                                           [PostgreSQL 16 (Alembic 20261208_0001)]
```

---

## B. Data Model (`PostgreSQL 16`)

| Table | Role & Core Columns | Constraints, Immutability & Concurrency |
|---|---|---|
| `rule_sets` | Draft workspace (`id`, `code`, `currency`, `draft_rules_json`, `draft_revision`, `next_version_number`) | Check constraints; optimistic locking (`expected_revision`) -> `409 DRAFT_REVISION_CONFLICT` |
| `rule_set_versions` | Append-only rule snapshots (`id`, `rule_set_id`, `version_number`, `rules_json`, `content_sha256`, `created_by`) | `trg_rule_set_versions_immutable` blocks `UPDATE`/`DELETE`; `UNIQUE(rule_set_id, version_number)` |
| `rule_set_activations` | Active pointer (`rule_set_id` PK, `active_version_id`, `active_version_number`, `published_at`) | 3-col composite FK `(active_version_id, rule_set_id, active_version_number)` -> `rule_set_versions` |
| `pricing_quotes` | Immutable quote ledger (`cart_input_json`, `customer_context_json`, `evaluated_at`, `engine_version`, `engine_build_id`, `termination_reason`, totals, `lines_json`, `pricing_trace_json`, `optimization_json`) | `trg_pricing_quotes_immutable` blocks `UPDATE`/`DELETE`; composite FK to rule version; conservation CHECKs (`final = orig - disc`) |
| `promotion_redemptions` | 30-day holds & claims (`id`, `rule_set_id`, `customer_id`, `rule_id`, `status`, `order_id`, `reserved_at`, `expires_at`, generated `active_range`) | `pg_advisory_xact_lock`; `btree_gist` `excl_redemption_30d_window`; DB `clock_timestamp()` & single-bind `order_id` triggers |

---

## C. Pricing, Optimization & Financial Allocation

- **Six Promotion Types:** Item/category `percentage` (basis points `1–10,000`) and `fixed`, `buy_x_get_y` (cheapest eligible get-units free via `slot_prices_m`), `bundle_price`, `order_spend_threshold` (`percentage`/`fixed`), and `nth_visit`.
- **Indexing & Candidate Generation:** `CompiledRuleIndex` compiles active snapshots into read-only SKU/category/order buckets sorted by `(-priority, rule_id)`. Streaming generation bounds candidates (`MAX_CANDIDATES_PER_RULE=1024`, `MAX_TOTAL_CANDIDATES=4096`) without duplicating identical item pairings.
- **Stacking, Exclusivity & Determinism:** At most one non-stackable rule per `CartUnit`; shared `exclusivity_group` members conflict; ties break via canonical `ScoreKey` (`final_total_minor`, non-stackable count, rule priority/order, canonical unit tuples).
- **Exact Branch-and-Bound & Guarded Decomposition:** Searches canonical `Phase A (NS unit) -> Phase B (ST unit) -> Phase C (Order)` with admissible lower-bound pruning (`lb > best_payable`) and order dominance. Under safe sparse preconditions (`exclusivity_groups <= 6`, safe order thresholds, no multi-rule % absorption), isolated components solve via superset dominance pruning and `2^K` subset-disjoint DP with exact Branch-and-Bound parity.
- **Integer Money & Largest-Remainder Allocation:** Strict `int` minor units (`bool`/`float` rejected); percentage discounts use `(amount * bps + 5000) // 10000`. `allocate_discount_minor()` spreads order discounts via `divmod(discount * weight, total_weight)` breaking ties toward the **last line** (`(-rem, -idx)`), conserving partial-return refunds (`calculate_order_return_refund()`).

---

## D. Consistency, Historical Replay & Failure Recovery

- **Immutable Versioning & Cutover:** Publish acquires `SELECT ... FOR UPDATE`, computes `content_sha256`, inserts `rule_set_versions`, flips `rule_set_activations`, emits `pg_notify`, and atomically swaps `CompiledRuleSetSnapshot` in `RuleSetSnapshotCache`. Concurrent quotes never mix two versions.
- **DB-Isolated Quoting & Historical Replay:** `PricingService.price_cart()` pins one active snapshot, reads active 30-day claims, **closes the DB connection before CPU search**, then writes `PricingQuoteModel`. `QuoteRepository.verify_and_replay_quote()` checks snapshot SHA-256 + stored conservation, reports non-recomputable `TIME_LIMIT` or engine/build mismatches (`STORED_SNAPSHOT_VERIFIED_*`), and recomputes deterministic quotes under historical version, `evaluated_at`, and `customer_context` (`REPLAY_EXACT_MATCH` vs `REPLAY_DIVERGENCE_DETECTED`).
- **Redemption Lifecycle & Recovery:** `Eligibility -> Reserve (RESERVED) -> Confirm (CONFIRMED) | Release (RELEASED)`. Expired confirms (`clock_timestamp() >= expires_at`) roll back caller TX, commit `EXPIRED` in a fresh TX, and return `409 RESERVATION_EXPIRED`. Abandoned holds are reaped by `ReservationExpirationSweeper` (`FOR UPDATE SKIP LOCKED`) or inline during `reserve()`. `/api/v1/health` checks liveness; `/api/v1/ready` gates on live DB connectivity (`200` vs sanitized `503`).

---

## E. Deliberately Excluded Scope & Limitations

- **Deliberate Omissions:** No **Redis** (in-process snapshot cache avoids external state; cross-replica lag is bounded by `RULE_CACHE_REFRESH_INTERVAL_SECONDS=2.0`); **modular monolith** over microservices; **no global quote/redemption listing APIs** or Level 3 draft simulation (`what-if`); **no external checkout/payment saga**.
- **Measured Performance Limitation (`200 RPS` Not Achieved):** While the pure in-process sparse engine passes `< 50 ms` (**`p95 = 37.39 ms`**, `N=60`, `25.04 ms` mean; Phase 7 `p95 = 45.09 ms`, `N=90`), the containerized HTTP service **missed** `p95 < 50 ms at 200 RPS` (`serial p95 = 99.18 ms`; scheduled `200 RPS` test of `2,000` calls achieved **`16.9 RPS`** and **`p95 = 7,658.89 ms`**, `0` errors), bottlenecked by synchronous PostgreSQL quote `INSERT + COMMIT` (`~58 ms` mean) and single-worker Uvicorn concurrency. **Do not claim `200 RPS` compliance.**
