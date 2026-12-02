# Smart Liquidation Engine — Phase 2 Policy Recommendations & Implemented Defaults (DEC-B01 to DEC-I01)

> [!IMPORTANT]
> **OWNER-DELEGATED IMPLEMENTATION RECORD (2026-12-02).**
> Pursuant to explicit Project Owner delegation dated **2026-12-02**, this document records the defensible defaults selected and implemented for **`DEC-B01` through `DEC-I01`** in the Phase 2 Smart Liquidation Engine, alongside the companion **`DEC-A01`** and **`DEC-J01`** decisions (PR #9).
> - **Facts vs. Selected Assumptions:** Spec rules and Phase 1 invariants are labeled **Fact**. Policy choices selected from candidate interpretations in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) are explicitly labeled **Selected Assumption / Defensible Default**.
> - **No Fabricated Business Data:** No empirical portfolio weights, backtest distributions, or unverified thresholds were invented.
> - **Preserved Production Blocker (`alpha_i`-Band Calibration):** Because `DEC-A01` Interpretation A bounds `BaseSellScore_i` to `[-0.40, +0.60]` in `NEUTRAL` (Section 7 base weights), Spec Section 14's `>= 0.70` tier is unreachable from `BaseSellScore` alone. Numeric recalibration of `alpha_i` thresholds remains an **UNRESOLVED BLOCKER** pending real portfolio backtest evidence; engineering parameterizes [`AlphaBandPolicy`](../../src/liquidation/policies.py) using Spec Section 14 v1.0 literal thresholds (`0.70`, `0.40`) strictly as a configurable baseline.

---

## 1. Summary Table: Selected Defaults (`DEC-A01`–`DEC-J01`)

| Decision | Topic | Selected Defensible Default | Status & Epistemic Basis | Implemented Module |
|---|---|---|---|---|
| **DEC-A01** | SellScore signs & directionality | Interpretation A (`Higher SellScore -> sell first`; `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`) | **Owner-Delegated Choice (2026-12-02)** — aligns with fiduciary tax protection, Spec Sec 15.1 `Tax_i_norm (asc)`, Sec 23; `alpha_i` calibration preserved as blocker | [`policies.py`](../../src/liquidation/policies.py), [`scoring.py`](../../src/liquidation/scoring.py) |
| **DEC-B01** | Regime weight normalization | `WeightNormalizationPolicy.UNCONDITIONAL` (`sum(w) == 1.00` for all regimes/urgencies) | **Selected Assumption / Defensible Default** — prevents `1.15` convexity violation in `RISK_OFF` without fabricating revised weights | [`scoring.py`](../../src/liquidation/scoring.py) |
| **DEC-B02** | Urgency weight shift (`TU <= 7`) | Spec Sec 9 exact additive shift (`w_L += 0.10`, `w_E = max(0.0, w_E - 0.05)`) then normalize (`w_E = 0.0` in urgent `RISK_OFF`; residual return sensitivity via `OC`) | **Selected Assumption / Defensible Default** — matches Spec Sec 9 and `test_regime_risk_off_high_urgency` without inventing a `w_E` floor | [`scoring.py`](../../src/liquidation/scoring.py) |
| **DEC-C01** | Intelligence layer interaction | Concurrent additive overlay (`TU <= 7`, raw `LP > 0.6`, `RISK_OFF`), clipped symmetrically at `±0.15` before stability checks | **Selected Assumption / Defensible Default** — matches Spec Sec 12/12A/22 and `phase-2-test-plan.md` intelligence scenarios | [`scoring.py`](../../src/liquidation/scoring.py) |
| **DEC-D01** | Real estate liquidation strategy | `RealEstateStrategyPolicy.PROTECT_ILLIQUID` (`-0.05 * (1 - L_norm)`) | **Selected Assumption / Defensible Default** — matches Spec Sec 12 `(default)` label and protects illiquid property absent a disposition desk | [`scoring.py`](../../src/liquidation/scoring.py) |
| **DEC-E01** | Single-asset override | `i* = argmax AdjSellScore` (`V_i >= R`, preserving 2-class survival); override iff `TotalSell > 0` and `SingleScore > MultiScore + 0.05` | **Selected Assumption / Defensible Default** — adopts register Interpretation A, avoiding Sec 17 `argmin` bug and truncated formula | [`allocation.py`](../../src/liquidation/allocation.py) |
| **DEC-F01** | Safety layer caps & shortfall | `ShortfallBehavior.STRICT_ADVISORY` (strict 80% per-class cap, redistribution up to `V_i * alpha_i`, 2-class survival, explicit `ShortfallWarning`) | **Selected Assumption / Defensible Default** — avoids silent relaxation of `alpha_i` or cap violations | [`allocation.py`](../../src/liquidation/allocation.py), [`engine.py`](../../src/liquidation/engine.py) |
| **DEC-G01** | Stability & churn ordering | Upfront churn eligibility filter (`holding < 14d` or `cooldown < 7d` -> `HOLD` in Sec 10) + Sec 13 `STABLE` (`|delta| < 0.10`) second-tier bucket | **Selected Assumption / Defensible Default** — prevents artificial shortfalls from post-allocation zeroing | [`allocation.py`](../../src/liquidation/allocation.py) |
| **DEC-H01** | Confidence score metric | `1 - variance(AdjReturn_norm, LP_norm, Risk_norm)` clamped to `[0, 1]`, sample variance (`ddof=1`, bounds `[2/3, 1.0]`) | **Selected Assumption / Defensible Default** — avoids mixing heterogeneous raw scales while giving wider `[2/3, 1.0]` spread than `ddof=0` | [`scoring.py`](../../src/liquidation/scoring.py) |
| **DEC-I01** | Output contract & empty semantics | `LiquidationPlan` with `allocations` (`SellAmount > 0`), `holds` (`HOLD` holdings), summary/shortfall metadata, `SELL >= 0.70` / `PARTIAL` on `SellPercentage`; `HOLD` on empty/ineligible | **Selected Assumption / Defensible Default** — reconciles Spec Sec 10 & Sec 21 with deterministic execution + audit views | [`engine.py`](../../src/liquidation/engine.py), [`liquidation.py`](../../src/api/v1/endpoints/liquidation.py) |
| **DEC-J01** | Input unit & horizon conventions | Strict `[0.0, 1.0]` engine-boundary decimals for `max_drawdown` (non-negative; negative upstream converted by ETL), `tax_rate`, `rebalance_threshold`; annualized decimals on shared horizon | **Owner-Delegated Choice (2026-12-02)** — prevents silent rebalance failure and `Risk` sign inversion | [`schemas.py`](../../src/liquidation/schemas.py), [`calculations.py`](../../src/liquidation/calculations.py) |

---

## 2. Architecture & Policy-Neutral Boundary Preserved

- [`PolicyRegistry`](../../src/liquidation/policy.py) remains strictly default-free (`PolicyRegistry()` reports all 11 decisions unresolved and raises `PolicyNotConfiguredError` on `require(...)`).
- All 11 decisions plus Section 14 `AlphaBandPolicy` are represented by explicit, immutable, hashable, picklable policy objects in [`src/liquidation/policies.py`](../../src/liquidation/policies.py), assembled via `create_phase2_policy_registry(...)` with keyword overrides.
- [`SmartLiquidationEngine`](../../src/liquidation/engine.py) calls `registry.require(...)` for all 11 `DecisionId`s and exposes `POST /api/v1/liquidation/plan` via [`src/api/v1/endpoints/liquidation.py`](../../src/api/v1/endpoints/liquidation.py).

---

## 3. Explicit Remaining Blockers Before Production Rollout

1. **Section 14 `alpha_i`-Band Numeric Calibration (`UNRESOLVED`):** Empirical client portfolio data is required to confirm or recalibrate the `(0.70, 0.40)` `AdjSellScore` cutoffs under `DEC-A01` Interpretation A (`BaseSellScore_i` in `[-0.40, +0.60]` under Section 7 base weights).
2. **Upstream ETL & Feed Audit (`DEC-J01` Integration):** Data Engineering must ensure live market/portfolio feeds convert negative `max_drawdown` values to `[0.0, 1.0]` magnitudes and emit `tax_rate`, `rebalance_threshold`, `expected_return`, and `volatility` in strict annualized decimals prior to calling the engine.
3. **Functional Co-Signatures (Governance):** Formal Finance, Quantitative Research, Risk/Compliance, and Data Engineering review/co-sign-off per [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) and [`.github/CODEOWNERS`](../../.github/CODEOWNERS).
