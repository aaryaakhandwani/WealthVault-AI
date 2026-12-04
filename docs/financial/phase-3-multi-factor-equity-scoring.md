# Phase 3: Multi-Factor Equity Scoring & Regime-Aware Engine

## Specification Basis
- **Base Multi-Factor Engine:** `finance/wealth_vault_app (3) (1).pdf` (Sections 1–8)
- **Production-Grade Extension:** `finance/wealth_vault_app_modified).pdf` (Sections 1–6)

## Implemented Components (`src/financial/equity_scoring.py`, `equity_schemas.py`, `equity_enums.py`)
1. **Point-in-Time Guards & Raw Derivations:** Rejects `available_as_of > as_of_date` and future `historical_factor_windows` to prevent lookahead leakage; derives cumulative returns (`1D`/`1W`/`1M`/`3M`/`6M`/`12M`), `MA50`, 252-day volatility/Sharpe/Sortino/MaxDD via `src.risk`, annual/quarterly ratios, and `USP2`/`USP3` without fabricating denominators or thresholds.
2. **Cross-Sectional Peer Normalization:** Selects sector peer groups when sector size `>= 20` (`min_sector_peer_size`) and falls back to universe otherwise; supports ordinal `PctRank`, Winsorized rank clipping, Empirical-Bayes sector shrinkage (`lambda_s = k / (k + n_s)`), and `0.5` neutral handling for missing inputs.
3. **Composite Factors & Macro Decision Mapping:** Computes `FundamentalScore`, `QuarterlyScore`, `MomentumScore` (MA50 trend filter), `RiskScore`, `USPScore`, `BaselineHealth`, `BusinessQualityScore`, `AdjBusinessQuality`, macro overlay `(MacroHV, MacroRO)` weights, `FundamentalComposite`, `DecisionScore`, and `BUY`/`HOLD`/`SELL` with 14-day / `0.10` delta churn control.
4. **Empirical & Regime Extensions:** Computes rolling cross-sectional `IC`, `RankIC`, pooled correlation, and stability-adjusted predictive weights (`OptimizedWeightedScore`), medium-term `MomentumScore*`, sector-relative `ValueScore`, sector-conditional `USPScore*` (patents disabled for non-innovation sectors), and 4-state `EquityMarketRegime` `FinalScore^(r)` via `classify_market_regime`.

## API Endpoint
- `POST /api/v1/financial/equity/score` (`src/api/v1/endpoints/financial.py`), emitting `DecisionScore` / `FinalScore^(r)` directly compatible with `POST /api/v1/portfolio/analyze` construction weights.
