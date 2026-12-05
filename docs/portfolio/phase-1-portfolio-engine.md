# Phase 1: Portfolio Engine — Valuation, Allocation, Risk & Construction

## Scope and Architecture Integration

Implements the foundational `src/portfolio/` engine and `POST /api/v1/portfolio/analyze` directly on top of `origin/main` without duplicating existing domain math:

- **Reuses `src/liquidation/enums.py`:** `AssetType`, `AssetClass`.
- **Reuses `src/financial/`:** `UnitScale`, `ValidityStatus`, and `normalize_monetary_value` for INR scale/FX normalization.
- **Reuses `src/risk/`:** `compute_diversification_score`, `compute_annualized_volatility`, `compute_max_drawdown`, `compute_sharpe_ratio`, and `compute_historical_var_cvar`.

## Grounded Specification Coverage

| Area | Implemented Capability | Spec Reference / Limitation |
| --- | --- | --- |
| **Multi-asset holding valuation & P&L** | Computes normalized position market values from `market_value` or `quantity * current_price` (never fabricating prices), flags `>1%` discrepancies (`OUTLIER_REVIEW`), isolates matched-subset unrealized P&L so uncosted holdings never inflate gains | Caller-supplied snapshots only; missing FX rates yield `UNIT_MISMATCH` |
| **Allocation aggregation** | Aggregates portfolio weights by `AssetClass`, `AssetType`, and `sector`; omits partial weights when any holding lacks a valid valuation | Prevents partial-weight denominator distortion (`INCOMPLETE_PORTFOLIO_WEIGHTS`) |
| **Portfolio performance & risk** | Validates chronological `PortfolioSnapshotPoint` series, computes TWR returns (supporting `net_external_flow` end-of-period adjustment), drawdown, volatility, Sharpe, and 95% VaR/CVaR via `src.risk` | Requires `>= 2` snapshots for returns and `>= 3` for volatility/Sharpe |
| **Diversification & Active Share** | `DiversificationScore = 1 - w^T R w` via `src.risk` and `ActiveShare = 0.5 * sum \|w_p - w_b\|` | `wealth_vault_app_modified).pdf` §7.5 & `mutual_funds _engine_1.pdf` §9.1 |
| **Portfolio construction & rebalancing** | Score-percentile selection, proportional sizing, feasible single-name/sector/asset-class cap projection, `Turnover = 0.5 * sum \|w_new - w_old\|`, and `NetReturn = GrossReturn - CostRate * Turnover`; companion `PROPOSAL_ONLY` reallocation endpoint in [`rebalance-proposal.md`](./rebalance-proposal.md) | `wealth_vault_app_modified).pdf` §7.1–7.4 (`CostRate` caller-supplied; infeasible caps marked `INVALID_INPUT`; no OMS trade execution per `PRQ-05`) |
