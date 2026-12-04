# Phase 4: Finance Engine V1 Sections 10–16 — Peer Benchmarking, Health Scoring, Risk Rules & ML Features

## Specification Basis
Implements the remaining non-statement modules of `finance/FINANCE ENGINE V1 multi investment (1).docx` (Sections 10.3 and 11–16) cleanly on top of Phase 1–2 ratio outputs (`analyze_company_financials`).

## Implemented Components (`src/financial/health_and_risk.py`, `health_schemas.py`)
1. **Market Risk Beta (§10.3):** `compute_market_risk_beta` aligns company/benchmark adjusted prices by date, computes `cov(r_c, r_b) / var(r_b)` with `min_matched_returns` and zero-variance `NOT_INTERPRETABLE` guards, isolated from accounting health.
2. **Reusable Sector/Industry Peer Benchmarking (§11):** `evaluate_peer_benchmarks` excludes banks/NBFCs/insurers, mismatched bases/accounting standards, and unavailable metrics with an explicit exclusion audit log; selects `INDUSTRY` (`>= 10` peers) over `SECTOR`; computes `P10`, `P25`, `median`, `P75`, `P90`, `mean`, `std_dev`; returns `INSUFFICIENT_PEERS` (with no fabricated percentile) for `0–4` peers and `PROVISIONAL` for `5–9`.
3. **0–100 Multi-Dimension Health Scoring (§12):** Weights Profitability (25%), Liquidity (15%), Leverage (20%), Cash-Flow Quality (20%), Growth (10%), and Efficiency (10%); enforces configurable `60%` metric & dimension weight coverage guardrails (`INSUFFICIENT_DATA` below threshold), YoY version-locked comparison, and labels (`STRONG`, `HEALTHY`, `MODERATE`, `WEAK`, `VERY_WEAK`, `INSUFFICIENT_DATA`).
4. **Rule-Based Risk Detection & Clustering (§13):** Evaluates solvency, coverage, leverage, cash-flow persistence, revenue/margin deterioration, data quality, official disclosures (`GOING_CONCERN_DISCLOSURE`, `DEFAULT_CONFIRMED`), and combined rules (`NOT_EVALUABLE` when inputs are missing) with deterministic `risk_cluster_id` deduplication.
5. **Quarterly → TTM Aggregation (§14.5) & ML Feature Export (§15.3):** `aggregate_quarterly_ttm` validates consecutive compatible quarters (including cumulative YTD subtraction) without substituting zeros for missing quarters; `build_ml_feature_records` emits point-in-time `feature_available_as_of` records.

## API Endpoint
- `POST /api/v1/financial/health-score` (`src/api/v1/endpoints/financial.py`).
