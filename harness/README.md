# PromoForge Verification Harness

This directory is strictly separated from production application code (`backend/app/`).
It will contain:
- `generators/`: Synthetic cart and promotion rule generators
- `golden_carts/`: 40-cart golden pack (including >=8 adversarial greedy-failure carts)
- `reference_solver/`: Independent brute-force reference solver for small carts
- `invariants/`: Financial, determinism, and compatibility invariant checkers
- `concurrency/`: Multi-replica / concurrent redemption and atomic publish test scripts
- `load/`: Load test scripts targeting p95 < 50 ms at 200 req/s (30-line cart, 500 rules)
- `reports/`: Measured benchmark outputs
