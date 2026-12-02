# Smart Liquidation Engine — `alpha_i` Calibration Audit & Upstream ETL Integration Notes

## 1. Can Spec Section 14 `(0.70, 0.40)` Remain as Configurable Default Thresholds?

**Assessment:** **Yes as a conservative provisional configurable baseline, with explicit calibration diagnostics — NO for full 3-tier `0.70` utilization without empirical calibration.**

Under `DEC-A01` Interpretation A (`LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`) and `DEC-B01`/`DEC-B02`/`DEC-C01`/`DEC-D01`, exact analytical bounds from [`compute_score_bounds`](../../src/liquidation/scoring.py) are:

| Regime | Urgency | Min Base | Max Base | Min Adj | Max Adj | `>= 0.40` Reachable? | `>= 0.70` Reachable? |
|---|---|---|---|---|---|---|---|
| `NEUTRAL` | `TU > 7` | `-0.4000` | `+0.6000` | `-0.4500` | `+0.6500` | Yes | **No** (max `+0.6500`) |
| `NEUTRAL` | `TU <= 7` | `-0.3333` | `+0.6667` | `-0.3833` | `+0.7667` | Yes | Overlay-only (`> +0.6667` base) |
| `RISK_ON` | `TU > 7` | `-0.5500` | `+0.4500` | `-0.6000` | `+0.5000` | Yes (`0.40..0.50`) | **No** (max `+0.5000`) |
| `RISK_ON` | `TU <= 7` | `-0.4762` | `+0.5238` | `-0.5262` | `+0.6238` | Yes | **No** (max `+0.6238`) |
| `RISK_OFF` | `TU > 7` | `-0.3043` | `+0.6957` | `-0.3543` | `+0.7957` | Yes | Overlay-only (`> +0.6957` base) |
| `RISK_OFF` | `TU <= 7` | `-0.2500` | `+0.7500` | `-0.3000` | `+0.9000` | Yes | Yes (base & overlay) |

### Why Retaining `(0.70, 0.40)` as Configurable Baseline Is Safe (Conservative Fallback)
1. Unreachable `>= 0.70` in `NEUTRAL (TU > 7)` and `RISK_ON` causes the engine to cap single-pass per-asset liquidation at **`alpha_i <= 0.40` (or `0.20`)** rather than aggressively selling `70%` of a position on uncalibrated scores.
2. When `alpha_i <= 0.40` cannot satisfy a large target `R`, `ShortfallBehavior.STRICT_ADVISORY` (`DEC-F01`) surfaces an explicit `PARTIAL_SHORTFALL` warning rather than silently violating limits.
3. [`diagnose_alpha_calibration`](../../src/liquidation/scoring.py), `LiquidationPlan.calibration_warnings`, and `GET /api/v1/liquidation/calibration-diagnostics` report exact reachability gaps at runtime so operators and callers are never misled.
4. Production recalibration of `AlphaBandPolicy` cutoffs remains an explicit open item requiring real client portfolio distributions (no synthetic business data fabricated).

---

## 2. Upstream `max_drawdown` ETL & API Contract Audit (`DEC-J01`)

- **Engine Boundary Contract ([`schemas.py`](../../src/liquidation/schemas.py), [`calculations.py`](../../src/liquidation/calculations.py)):**
  - `max_drawdown` must be a non-negative finite decimal magnitude in `[0.0, 1.0]`. Negative values (e.g. `-0.25`) and percentage values (`> 1.0`) are rejected with HTTP `422` (`POST /api/v1/liquidation/plan`) / `LiquidationValidationError`.
  - `tax_rate` and `rebalance_threshold` enforce `[0.0, 1.0]` decimals; percentage-point values (`15.0`, `5.0`) are rejected without silent `/ 100` guessing.
  - `timestamp`, `purchase_timestamp`, and `last_sell_timestamp` require timezone-aware ISO datetimes; `NaN`/`Infinity` and booleans on numeric fields are rejected.
  - API asset count is bounded (`MAX_API_ASSETS = 10_000` in [`liquidation.py`](../../src/api/v1/endpoints/liquidation.py)) per [`phase-1.md`](phase-1.md) Section 5.2 item 7.
- **Required ETL Contract Before Live Feed Integration:**
  - Upstream data pipelines supplying signed negative drawdowns (e.g., `-0.25`) must convert `DD_etl = abs(DD_raw)` (and verify `0.0 <= DD_etl <= 1.0`) before constructing `LiquidationRequest` payloads.
  - Upstream pipelines must emit `expected_return` (`mu_i`) and `volatility` (`sigma_i`) in annualized decimals on the same documented horizon across all `AssetType`s.
