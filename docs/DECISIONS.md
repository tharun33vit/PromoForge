# Architecture Decision Records (ADRs)

## ADR-001: Modular Monolith Architecture
- **Status:** Accepted (Phase 0)
- **Context:** Aptos P3 requires p95 < 50 ms latency, deterministic best-price optimization, and clean module boundaries.
- **Decision:** Implement PromoForge as a modular monolith in Python 3.12 / FastAPI, keeping `pricing/` and `financial/` pure and independent of HTTP/DB.
- **Trade-offs:** Simpler deployment, zero inter-service serialization overhead, easier testing. Horizontal scaling uses stateless API replicas backed by PostgreSQL.

## ADR-002: Integer Minor Units for Monetary Values
- **Status:** Accepted (Phase 0)
- **Context:** P3 requires exact cent conservation when spreading discounts across lines and computing partial returns.
- **Decision:** Represent all money as integer minor units (`int`) with explicit currency codes. Floating-point arithmetic is forbidden for money.
- **Trade-offs:** Eliminates rounding drift; requires explicit formatting at API/UI boundaries.

## ADR-003: PostgreSQL Primary Store Without Redis (Initial)
- **Status:** Accepted (Phase 0)
- **Context:** P3 requires pricing not to block on the database, atomic version publishing across replicas, and concurrency-safe once-per-30-days redemptions.
- **Decision:** Use PostgreSQL 16 as the sole persistent store, paired with immutable in-memory compiled rule-set snapshots per replica. Defer Redis unless load/replica benchmarks demonstrate a concrete need.
- **Trade-offs:** Fewer moving parts in Docker Compose; relies on efficient in-memory rule indexing and PostgreSQL ACID transactions for redemptions.

## ADR-004: React/TypeScript Frontend Classified as Optional Enhancement
- **Status:** Accepted (Phase 0)
- **Context:** The master plan specifies an 8-screen SaaS dashboard, whereas the authoritative Aptos P3 PDFs do not require a UI.
- **Decision:** Scaffold a minimal Vite/React/TypeScript shell in Phase 0 and defer full dashboard implementation to Phase 6, only after all core P3 backend and harness requirements are verified.
