# 12-Layer Mutual Fund Decision Engine (`DecisionScoreMF`)

## Scope and Specification Basis

Implements `src/portfolio/mutual_funds.py`, `src/portfolio/mf_schemas.py`, and `POST /api/v1/portfolio/mutual-funds/evaluate` directly from `finance/mutual_funds _engine_1.pdf` (Sections 1–17), stacked cleanly on Portfolio Engine Phase 1 (`PR #16`).

- **Reuses `src/risk/`:** `compute_sharpe_ratio`, `compute_sortino_ratio`, `compute_max_drawdown`, `compute_historical_var_cvar`, `evaluate_crash_windows`, `compute_average_recovery_days`, and `compute_volatility_clustering`.

## Implemented Specification Highlights

1. **Cross-Sectional Peer Ranking (§4.1–§4.2):** Ascending rank normalization `(Rank - 1) / (N - 1)` with averaged ties, equal-value `0.5` neutral assignment, and missing primitive `0.5` fallback tracked explicitly via `data_coverage`.
2. **Layers 1–9 (`FundamentalQuality`, `ManagerSkill`, `ForwardOutperformanceProb`, `RegimeRobustness`, `PortfolioQualityScore`, `EdgeScore`, `RiskBehaviorScore`, `TimeStructureScore`, `CostEfficiencyScore`):** Supports raw time-series derivation (rolling OLS alpha/IR, capture ratios, 6M AUM flow rate, Active Share, Sector Drift, crash windows, recovery days, volatility clustering) or precomputed scalar primitives.
3. **Layer 10 Investor Classification (§14):** Role (`CORE` vs `SATELLITE`), `sip_suitable`, `lump_sum_preferred`, `risk_bucket` (`Conservative`/`Moderate`/`Aggressive`), and `horizon_bucket`.
4. **Layer 12 Decision Engine & Churn Control (§16):** Non-linear interactions (`sqrt(Q*S)`, `sqrt(S*F)`), conditional `EdgeRiskPenalty` and `RegimePenalty`, peer-ranked `AgreementScore` + `DataCoverage` confidence, five-band action mapping, and 30-day/`0.10` score-delta hysteresis.
