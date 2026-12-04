# Gold Quantitative Decision Engine v1.0 (`DecisionScoreGold`)

## Scope and Specification Source

Implements Blocks 1–5 and final recommendation mapping in `src/recommendations/gold.py` plus `POST /api/v1/recommendations/gold` per `finance/gold_v1 (1).docx`.

- **Reuses `src/risk/`:** `compute_max_drawdown` (1Y drawdown magnitude converted safely per `DEC-J01`) and `compute_historical_var_cvar` (worst 5% daily tail return for `CrashScore_gold` and 10% equity tail threshold for `TailCorrScore_gold`).
- **Reuses `src/financial.enums.ValidityStatus`:** Explicit per-block and overall validity status tracking.

## Block Decomposition

1. **`ForwardComposite_gold` (`w_FWD = 0.30`):** Linear clamped expectation `0.5 + 0.5 * clamp(expected_change_pct, -10, +10) / 10`.
2. **`RiskComposite_gold` (`w_RISK = 0.25`):** `0.30 * GoodVolScore + 0.25 * DDScore + 0.25 * CrashScore_gold + 0.20 * TailCorrScore_gold`.
3. **`TechnicalComposite_gold` (`w_TECH = 0.15`):** Exact agreement mapping (`RSI_Agree` and `MACD_Agree`) across `Uptrend`, `Downtrend`, and `Stable`.
4. **`MacroComposite_gold` (`w_MACRO = 0.15`):** `HedgeScore_gold = (RRScore + RiskRegScore + TailCorrScore_gold) / 3.0`, combined via `0.6 * HedgeScore_gold + 0.4 * ForwardComposite_gold`.
5. **`ModelComposite_gold` / `Confidence_gold` (`w_MODEL = 0.15`):** `0.35 * AccScore + 0.20 * StabScore + 0.20 * ErrStabScore + 0.15 * CoverageScore + 0.10 * RegimeMatchScore`.

## Missing-Data & Non-Fabrication Invariants

- Macro regimes (`real_rate_regime`, `risk_regime`), ML error/MAPE/coverage metrics, and price series are **never fabricated or silently defaulted**.
- If any required input for a sub-score or composite block is omitted, valid blocks are still reported transparently while `decision_score` and `recommendation` remain `None` with explicit `MISSING_INPUT` / `NOT_INTERPRETABLE` status and structured `issues`.
