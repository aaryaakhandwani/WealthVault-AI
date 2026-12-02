# Phase 1: Quantitative Risk, Market Regime & Stress-Testing Engine

## Scope and Independence

This deliverable implements the foundational pure-Python `src/risk/` calculation engine (zero external numeric dependencies beyond Python's standard library) and adds GitHub Actions CI (`pytest -v` on Python 3.10 and 3.11) in `.github/workflows/ci.yml`.

It is isolated from pending Smart Liquidation PRs (`#9`, `#11`, `#12`) and touches only `.github/workflows/ci.yml`, `src/risk/*`, `tests/risk/*`, and `docs/risk/*`.

## Implemented Specification Mapping

| Module | Capability | Reference Basis |
| --- | --- | --- |
| `src/risk/metrics.py` | Simple returns, 252-day annualized volatility, Sharpe ratio, Sortino ratio (target downside deviation), non-negative `[0, 1]` drawdown series & `MaxDD` (optional `signed=True`), peak-to-recovery bars, historical VaR/CVaR, lag-1 squared-return volatility clustering `Corr(R_t^2, R_{t-1}^2)` | `finance/mutual_funds _engine_1.pdf` Sections 5 & 11 (Fact) |
| `src/risk/metrics.py` | Portfolio `DiversificationScore = 1 - sum_i sum_j w_i w_j rho_ij` | `finance/wealth_vault_app_modified).pdf` Section 7.5 (Fact) |
| `src/risk/regime.py` | Four-state equity regime detection (`LowVol-UpTrend`, `LowVol-DownTrend`, `HighVol-Correction`, `Crisis`) using `sigma_market`, `MA_short`, `MA_long`, and `DD_index` | `finance/wealth_vault_app_modified).pdf` Section 6.1–6.2 (Fact) |
| `src/risk/stress.py` | Crash-window cumulative & benchmark excess returns (`evaluate_crash_windows`) and instantaneous portfolio shock stress testing (`apply_portfolio_stress_shocks`) | `finance/mutual_funds _engine_1.pdf` Section 11.2 (Fact) |

## Explicit Policy and Calibration Guardrails

1. **Drawdown convention (`DEC-J01` alignment):** Drawdown series and `compute_max_drawdown` default to non-negative magnitudes in `[0.0, 1.0]` (`(peak - price) / peak`). Callers needing signed drawdowns (`(price - peak) / peak`) can pass `signed=True` to `compute_drawdown_series`.
2. **No fabricated regime calibration:** Per `finance/wealth_vault_app_modified).pdf` Section 6.2, `(theta_sigma_low, theta_sigma_high, theta_dd_mild, theta_dd_severe)` are empirical design parameters. `RegimeThresholds` enforces valid ordering (`0 <= sigma_low <= sigma_high`, `0 <= dd_mild <= dd_severe <= 1.0`) and intentionally has **no hardcoded defaults** until Quant calibration defines production thresholds.
3. **Strict boundary validation:** All entry points reject `bool`, `NaN`, `inf`, invalid shapes, negative prices, invalid correlation matrices, and zero-denominator statistics with `RiskValidationError`.
