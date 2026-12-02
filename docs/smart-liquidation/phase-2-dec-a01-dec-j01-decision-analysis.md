# Smart Liquidation Engine — Phase 2 Policy Decision Analysis & Record: DEC-A01 & DEC-J01

> [!IMPORTANT]
> **OWNER-DELEGATED DECISIONS RECORDED (2026-12-02) — `alpha_i`-BAND CALIBRATION PRESERVED AS BLOCKER.**
> Pursuant to explicit Project Owner delegation dated **2026-12-02** (without relying on any prior implied approval), conservative, internally consistent policy choices are selected and recorded below for **`DEC-A01`** and **`DEC-J01`**:
> - **`DEC-A01` (Owner-Delegated Decision, 2026-12-02):** **Interpretation A** (`FiduciaryCostPenaltyStrategy`) — higher `SellScore` / `AdjSellScore` means **sell first**; 6-factor signs are `LIQUIDITY` `+1` (`+`), `RISK` `+1` (`+`), `TAX` `-1` (`-`), `LOSS_PROBABILITY` `+1` (`+`), `OPPORTUNITY_COST` `-1` (`-`), `ADJUSTED_RETURN` `-1` (`-`).
> - **`DEC-J01` (Owner-Delegated Decision, 2026-12-02):** Strict engine-boundary decimals — `max_drawdown` as non-negative magnitude in `[0.0, 1.0]` with upstream negative feeds converted by caller/Data Engineering ETL prior to the engine boundary; `tax_rate` and `rebalance_threshold` in `[0.0, 1.0]` with percentage-point values (`> 1.0`) rejected at the engine boundary (no silent `/ 100`); `expected_return` and `volatility` as annualized decimals on the same documented horizon across all 7 `AssetType`s.
> - **Preserved Blocker — Section 14 `alpha_i`-Band Numeric Calibration (`UNRESOLVED`):** Under `DEC-A01` Interpretation A and Spec Section 7 base weights, `BaseSellScore_i` is bounded in `[-0.40, +0.60]`, making Spec Section 14's `>= 0.70` (`alpha_i = 0.70`) band unreachable from `BaseSellScore` alone. Because the repository contains no empirical client portfolio dataset for calibration (and business data must not be fabricated), **numeric recalibration of Section 14 `alpha_i` thresholds remains an unresolved blocker** for production calibration (Spec Section 14 v1.0 bands `(0.70, 0.40)` serve only as an explicit configurable baseline in engineering).
> - **Governance Attribution:** Recorded strictly under **Project Owner delegation dated 2026-12-02**; independent Finance, Quantitative Research, or Data Engineering co-signatures are not claimed here.

---

## Document Metadata & Source Baseline

- **Target Decisions:** `DEC-A01` (SellScore directionality and factor contribution signs) and `DEC-J01` (Input convention standardization: drawdown, tax rate, horizon)
- **Decision Status:**
  - **`DEC-A01`:** **Owner-Delegated Decision Recorded (2026-12-02)** — Interpretation A (`LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`; higher `SellScore` = sell first).
  - **`DEC-J01`:** **Owner-Delegated Decision Recorded (2026-12-02)** — Strict engine-boundary `[0.0, 1.0]` decimals + annualized horizon parity.
  - **Open Production Calibration Blocker:** Section 14 `alpha_i`-band numeric recalibration (**UNRESOLVED** — insufficient empirical portfolio data).
  - **Companion Decisions (`DEC-B01`–`DEC-I01`):** Addressed in the companion Phase 2 policy & implementation PR (`docs/smart-liquidation/phase-2-policy-decisions-b-to-i.md` / implementation branch).
- **Base Repository Revision:** `origin/main` at commit `00478c7f76b195b8c157fc271ccd7ec80b49046e` (includes merged PR #4, PR #5, PR #6, PR #7, PR #8, and PR #10)
- **Primary Specification Inspected:** [`finance/liquidation engine _slight imporve (1).pdf`](<../../finance/liquidation engine _slight imporve (1).pdf>) (v1.0 Refined, pages 1–9)
- **Repository Governance & Documentation Inspected:**
  - [Phase 1 Foundation (`phase-1.md`)](phase-1.md)
  - [Phase 2 Business Decision Register (`phase-2-business-decisions.md`)](phase-2-business-decisions.md)
  - [Phase 2 Stakeholder Decision Review Pack (`phase-2-stakeholder-decision-review.md`)](phase-2-stakeholder-decision-review.md)
  - [Phase 2 Policy-Independent Foundations (`phase-2-foundations.md`)](phase-2-foundations.md)
  - [Phase 2 Test Plan (`phase-2-test-plan.md`)](phase-2-test-plan.md)
  - [Repository Code Owners (`.github/CODEOWNERS`)](../../.github/CODEOWNERS)
- **Source & Test Files Inspected:**
  - [`src/liquidation/__init__.py`](../../src/liquidation/__init__.py)
  - [`src/liquidation/enums.py`](../../src/liquidation/enums.py)
  - [`src/liquidation/exceptions.py`](../../src/liquidation/exceptions.py)
  - [`src/liquidation/schemas.py`](../../src/liquidation/schemas.py)
  - [`src/liquidation/calculations.py`](../../src/liquidation/calculations.py)
  - [`src/liquidation/normalization.py`](../../src/liquidation/normalization.py)
  - [`src/liquidation/factors.py`](../../src/liquidation/factors.py)
  - [`src/liquidation/weights.py`](../../src/liquidation/weights.py)
  - [`src/liquidation/policy.py`](../../src/liquidation/policy.py)
  - [`src/liquidation/scoring_utils.py`](../../src/liquidation/scoring_utils.py)
  - [`tests/liquidation/test_calculations.py`](../../tests/liquidation/test_calculations.py)
  - [`tests/liquidation/test_factors.py`](../../tests/liquidation/test_factors.py)
  - [`tests/liquidation/test_normalization.py`](../../tests/liquidation/test_normalization.py)
  - [`tests/liquidation/test_policy.py`](../../tests/liquidation/test_policy.py)
  - [`tests/liquidation/test_schemas.py`](../../tests/liquidation/test_schemas.py)
  - [`tests/liquidation/test_scoring_utils.py`](../../tests/liquidation/test_scoring_utils.py)
  - [`tests/liquidation/test_weights.py`](../../tests/liquidation/test_weights.py)

### Epistemic Labeling Convention

Every claim in this analysis is categorized using the following explicit labels:

| Label | Meaning |
|---|---|
| **Source-Backed Fact** | Directly verified in the PDF specification, repository documentation, or `src/` / `tests/` code on `origin/main` (`00478c7`). |
| **Owner-Delegated Decision (2026-12-02)** | Policy choice selected under explicit Project Owner delegation dated `2026-12-02`, without claiming independent Finance/Quant/Data Engineering co-signatures. |
| **Grounded Option (Historical Candidate)** | An option or interpretation explicitly stated in `phase-2-business-decisions.md` or `phase-2-stakeholder-decision-review.md` prior to this decision. |
| **Analysis / Reviewer Observation** | Mathematical derivation, dependency trace, or inconsistency identified by inspecting the specification and code together. |
| **Unresolved Blocker / Open Question** | A gap (specifically Section 14 `alpha_i`-band numeric calibration) that cannot be resolved without empirical portfolio data or external human input. |

---

## 1. Executive Summary: Why DEC-A01 and DEC-J01 Gate Phase 2 Scoring

`DEC-J01` and `DEC-A01` sit at the two boundaries of the policy-independent Phase 2 factor pipeline implemented in [`src/liquidation/factors.py`](../../src/liquidation/factors.py):

1. **Upstream Input Boundary (`DEC-J01` — Owner-Delegated Decision, 2026-12-02):** At the `origin/main` (`00478c7`) baseline, [`compute_derived_metrics`](../../src/liquidation/calculations.py) and [`prepare_factors`](../../src/liquidation/factors.py) pass Phase 1 inputs straight through without unit conversions or drawdown sign adjustments, leaving `RISK`, `TAX`, and `OPPORTUNITY_COST` in `FactorTable` provisional ([`phase-2-foundations.md`](phase-2-foundations.md)). Under the **2026-12-02 Owner-Delegated Decision**, `DEC-J01` standardizes the engine boundary on strict `[0.0, 1.0]` decimals for `max_drawdown` (non-negative magnitude; negative upstream feeds converted by Data Engineering ETL), `tax_rate`, and `rebalance_threshold` (percentage-point inputs `> 1.0` rejected), and annualized decimals on the same documented horizon for `expected_return` and `volatility`.
2. **Downstream Scoring Boundary (`DEC-A01` — Owner-Delegated Decision, 2026-12-02):** Once `FactorTable` produces normalized `[0.0, 1.0]` columns and `FactorWeights` supplies non-negative weights, computing `BaseSellScore_i` requires a signed linear combination. Under the **2026-12-02 Owner-Delegated Decision**, `DEC-A01` selects **Interpretation A**, confirms higher `SellScore` means **sell first**, and sets the 6-factor sign vector to `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`.

**Preserved Production Calibration Blocker:** Because `DEC-A01` Interpretation A bounds `BaseSellScore_i` to `[-0.40, +0.60]` under Section 7 base weights, Spec Section 14's `>= 0.70` tier is unreachable from `BaseSellScore` alone. Without real portfolio calibration data (and refusing to fabricate business data), **Section 14 `alpha_i`-band numeric recalibration remains an unresolved blocker** for production calibration, even while engineering proceeds with a configurable `AlphaBandPolicy` defaulting to the Spec v1.0 thresholds (`0.70`, `0.40`).

---

## 2. DEC-A01: SellScore Directionality and Factor Contribution Signs

### 2.1 Source-Backed Facts & Baseline History

- **Recorded Decision Status:** **Owner-Delegated Decision Recorded (2026-12-02)** — selects **Interpretation A** (`Higher SellScore -> sell first`; `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`). Independent Finance and Head of Quantitative Research co-signatures are not claimed here.
- **Historical Baseline (`origin/main` `00478c7`):** Prior to this `2026-12-02` delegated decision, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 20, 64), [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 7, 119, 744), and [`phase-2-foundations.md`](phase-2-foundations.md) (lines 33, 37) recorded `DEC-A01` as `PENDING` and **`YES — Direct Blocker for Scoring`**.
- **Specification Text Directly Observed in [`finance/liquidation engine _slight imporve (1).pdf`](<../../finance/liquidation engine _slight imporve (1).pdf>):**
  - **Section 7 (Base Weights, p. 2):** Lists `w_L = 0.25 (Liquidity)`, `w_R = 0.20 (Risk)`, `w_T = 0.15 (Tax)`, `w_P = 0.15 (Loss probability)`, `w_OC = 0.15 (Opportunity cost)`, and `w_E = 0.10 (Adjusted return, negative in score)`. Only `w_E` carries the parenthetical `(negative in score)`.
  - **Section 11 (Core Sell Score, p. 3):** States `Higher SellScore_i -> more attractive to sell.` Displays six terms on separate lines: `( w_L × L_i_norm )`, `( w_R × Risk_i_norm )`, `( w_T × Tax_i_norm )`, `( w_P × LP_i_norm )`, `( w_OC × OC_i_norm )`, and `− ( w_E × AdjReturn_i_norm )`. Visually in the PDF, only the `AdjReturn_i_norm` term has an explicit minus sign while the `+` signs between the preceding five parenthesized terms are omitted in the PDF layout (`phase-2-business-decisions.md` line 47 transcribes those five terms as positive `+`).
  - **Section 15.1 (Sort Order, p. 5) — directly verified in PDF:** Within each bucket (`Non-STABLE` then `STABLE`), eligible assets are sorted by: `AdjSellScore_i (desc)`, then `L_i_norm (desc)`, then **`Tax_i_norm (asc)`**.
  - **Section 17 / 17.1 (Single Asset Optimization, p. 6–7):** Defines `SingleScore_i` with `(w_L × L_i_norm)`, `(w_T × Tax_i_norm)`, `(w_R × Risk_i_norm)`, `− (w_E × AdjReturn_i_norm)`, selects `i* = argmin_i SingleScore_i`, and overrides when `SingleCost + delta < MultiCost` (where `MultiCost` is the `SellAmount_i`-weighted average `SellScore`). Tracked under `DEC-E01`.
  - **Section 21A (Explanation Engine, p. 8):** Explicitly writes `Tax contribution = w_T × Tax_i_norm`, `OC contribution = w_OC × OC_i_norm`, and `AdjReturn contribution = − w_E × AdjReturn_i_norm` (only `AdjReturn` is negative). Specifies: `"Ensure no contradictory or trivial factors are mentioned"` and ignores contributions with `magnitude < epsilon` (e.g., `0.02`).
  - **Section 23 (Core Principle, p. 9):** States:
    `Decision = Future Potential (AdjReturn) − Risk − Liquidity cost − Tax impact − Constraints (lock-ins, churn rules) ± Market condition ± Urgency`.
- **Phase 1 & Phase 2 Codebase Facts (`origin/main` `00478c7`):**
  - [`phase-1.md`](phase-1.md) Section 6 item 1 deferred `Final SellScore Formula & Tax/Opportunity-Cost Signs (Sections 11 & 23)` to Phase 2.
  - [`src/liquidation/calculations.py`](../../src/liquidation/calculations.py): `calculate_tax` computes `max(0.0, G) * T` (losses yield `0.0`); `calculate_opportunity_cost` computes `mu * V`.
  - [`src/liquidation/factors.py`](../../src/liquidation/factors.py): `prepare_factors` normalizes all 6 factors to `[0.0, 1.0]` with missing/constant/single values mapped to `0.5`, applying no signs or weights.
  - [`src/liquidation/weights.py`](../../src/liquidation/weights.py): `FactorWeights` rejects negative weights (`< 0.0`). Both the module docstring and [`phase-2-foundations.md`](phase-2-foundations.md) (line 17) note this assumes signs are applied outside `FactorWeights`.
  - [`src/liquidation/policy.py`](../../src/liquidation/policy.py): `PolicyRegistry.require(DecisionId.DEC_A01)` enforces explicit policy configuration (`PolicyNotConfiguredError` if absent).
  - [`docs/smart-liquidation/phase-2-test-plan.md`](phase-2-test-plan.md): `test_sell_score_calculation_invariants` (line 43) requires `DEC-A01` sign specification; `test_factor_contributions_sum_integrity` (line 52) and `test_explain_contribution_reconciliation` (line 92) require contribution sums to reconcile within `1e-9`.

### 2.2 Selected Policy & Grounded Historical Options

#### Selected Policy (Owner-Delegated Decision, 2026-12-02)

$$\text{SellScore}_i = + w_L L_{\text{norm}} + w_R \text{Risk}_{\text{norm}} + w_P LP_{\text{norm}} - w_T \text{Tax}_{\text{norm}} - w_{OC} OC_{\text{norm}} - w_E \text{AdjReturn}_{\text{norm}}$$

- **Selected Option:** **Interpretation A** (`FiduciaryCostPenaltyStrategy` — Tax and Opportunity Cost penalize selling).
- **Directionality:** Higher `SellScore_i` / `AdjSellScore_i` means **more attractive to sell / sell first**.
- **Selected 6-Factor Sign Vector:** `LIQUIDITY` `+1` (`+`), `RISK` `+1` (`+`), `TAX` `-1` (`-`), `LOSS_PROBABILITY` `+1` (`+`), `OPPORTUNITY_COST` `-1` (`-`), `ADJUSTED_RETURN` `-1` (`-`).
- **Why Defensible & Conservative:**
  1. Aligns with wealth management fiduciary tax protection (`Tax_norm` and `OC_norm` reduce sell attractiveness).
  2. Reconciles Spec Section 15.1 (`Tax_i_norm (asc)` tie-breaker prefers selling lower-tax assets first) and Spec Section 23 (`- Liquidity cost - Tax impact`) with Section 11's `"Higher SellScore_i -> more attractive to sell"`.
  3. Preserves `FactorWeights` non-negativity (`>= 0.0`) because signs are applied in the `SellScore` formula rather than inside weights.
  4. Avoids the tax-loss harvesting paradox (`Analysis` below): under Spec Section 5's `Tax_i = max(0, G_i) * T_i`, loss-making assets have `Tax_i = 0.0`, so `+Tax` (Interpretation B) would actually sell *high-gain, high-tax* assets first while leaving loss-making assets at `0.0`.

#### Grounded Historical Options Evaluated

From [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 53–58) and [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 127–134):

1. **Interpretation A — Tax & Opportunity Cost Penalize Selling (Selected 2026-12-02 under Owner Delegation):** Subtract `w_T * Tax_norm` and `w_OC * OC_norm`.
2. **Interpretation B — Section 11 Literal (Rejected):** Add `+ w_T * Tax_norm` and `+ w_OC * OC_norm` (causes severe tax inefficiency and contradicts Section 15.1 tie-breaking).
3. **Interpretation C — Inverted `SellScore` Minimization (Rejected):** Define `SellScore` as retention desirability and invert all sort orders, thresholds, and overlays.

#### Reconciliation of Spec & Framing Points

- **Framing A1 — Full 6-Factor Sign Vector (`RQ-A01-1`):** Explicitly settled by specifying all six signs (`LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`).
- **Framing A2 — Tax-Loss Harvesting (`RQ-A01-2`, Analysis):** Not applicable under `Tax_i = max(0, G_i) * T_i`, which floors losses at `0.0`. Active tax-loss harvesting bonuses would require a separate future policy changing Spec Section 5 `Tax_i` itself.
- **Framing A3 — Spec Contradiction Resolution (Analysis):** Section 11/21A's literal `+Tax` and `+OC` are treated as sign errors relative to Section 15.1 (`Tax_i_norm asc`) and Section 23 (`- Tax impact`). Section 23's `Decision = ...` expression is recognized as retention-oriented while `SellScore` is sell-oriented.

### 2.3 Consequences

| Dimension | Interpretation A (`-Tax`, `-OC`) *(Selected 2026-12-02)* | Interpretation B (`+Tax`, `+OC`, Sec 11/21A literal) *(Not Selected)* | Interpretation C (Minimize `SellScore`) *(Not Selected)* |
|---|---|---|---|
| **Tax Efficiency & Fiduciary Behavior** | **Source-backed (register):** Protects high-gain/high-tax assets; aligns with fiduciary standards and Section 15.1 `Tax_i_norm (asc)` tie-breaker *(analysis)*. | **Source-backed (register):** Severe tax inefficiency — liquidates highest-tax-liability assets before zero-tax assets. | Depends on retention score signs. |
| **Opportunity Cost (`OC = mu * V`) Behavior** | *(Analysis)* Protects large positions with high positive expected return (`mu * V`), while depreciating positions (`mu < 0`) get `OC_norm = 0.0` (least protected). | *(Analysis)* Penalizes holding high-return positions by pushing them to the top of the sell queue. | Must invert all downstream comparisons. |
| **Score Range & Section 14 `alpha_i` Band Reachability** | *(Analysis — pure arithmetic)* Under Sec 7 base weights (`NEUTRAL`, `TU > 7`), positive weights sum to `w_L + w_R + w_P = 0.60` and negative weights sum to `w_T + w_OC + w_E = 0.40`. `BaseSellScore_i` lies strictly in **`[-0.40, +0.60]`** (and at most `+0.75` with max `+0.15` intelligence overlay). Under `RISK_OFF` normalized weights (`w_L + w_R + w_P ≈ 0.6957`), `BaseSellScore_i <= +0.6957`. Thus Spec Section 14's `>= 0.70` (`alpha_i = 0.70`) band is **unreachable** from `BaseSellScore` alone — preserving **`alpha_i`-band numeric calibration as an unresolved production blocker**. | *(Analysis)* Under Sec 7 base weights, positive weights sum to `0.90` and negative weight is `0.10`, so `BaseSellScore_i` lies in `[-0.10, +0.90]`. | **Source-backed (register):** Requires inverting all Section 15.1 sort orders, plus Section 14 `alpha_i` thresholds and overlays. |
| **Explanation Engine (Sec 21A)** | *(Analysis)* Negative contributions (`-w_T * Tax_norm`, `-w_OC * OC_norm`, `-w_E * AdjReturn_norm`) must be phrased without contradicting a sell action (e.g., citing lower tax / lower opportunity cost or focusing explanations on positive sell drivers while preserving exact mathematical attribution). | Explaining `"Sell because higher tax"` contradicts client intent. | Requires inverted explanation text. |

### 2.4 Implementation Dependencies

1. **`PolicyRegistry` Gate ([`src/liquidation/policy.py`](../../src/liquidation/policy.py)):** `SellScore` components obtain `DEC-A01` via `PolicyRegistry.require(DecisionId.DEC_A01)` (configured with Interpretation A policy when building the default/configured engine).
2. **`FactorWeights` Validation ([`src/liquidation/weights.py`](../../src/liquidation/weights.py)):** Non-negative validation (`>= 0.0`) remains valid as-is because signs live in the `DEC-A01` policy, not inside `FactorWeights`.
3. **Downstream Dependencies:**
   - **`DEC-B02`:** Residual return sensitivity through `OC` uses `-w_OC * OC_norm`.
   - **`DEC-E01`:** `SingleScore` and `MultiScore` use identical Interpretation A `AdjSellScore` directionality (`argmax`).
   - **`DEC-C01` / `DEC-D01`:** Context overlays align with `"higher AdjSellScore -> sell first"`.
   - **Section 14 `alpha_i`-Band Calibration (Preserved Blocker):** Engineering parameterizes `alpha_i` bands via policy (using Spec v1.0 thresholds `0.70` / `0.40` only as an explicit configurable baseline), while **numeric recalibration of `alpha_i` bands remains a preserved production blocker** pending empirical portfolio backtest evidence.

### 2.5 Test Implications

- `test_sell_score_calculation_invariants` ([`phase-2-test-plan.md`](phase-2-test-plan.md) line 43) can now be parameterized against Interpretation A (`LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`).
- Confirmed reconciliation invariants (`test_factor_contributions_sum_integrity`, `test_explain_contribution_reconciliation` within `1e-9`) and explanation filtering (`|contribution| >= 0.02`, non-contradictory wording) apply directly.
- `PolicyRegistry` itself must remain default-free (`PolicyRegistry()` empty -> all 11 unresolved, `TestNoDefaultsGuards` in [`tests/liquidation/test_policy.py`](../../tests/liquidation/test_policy.py) preserved).

### 2.6 Validation & Data Requirements (Including Preserved Calibration Blocker)

1. **Unresolved Blocker — Section 14 `alpha_i`-Band Empirical Calibration:** Because `BaseSellScore_i` under Interpretation A spans `[-0.40, +0.60]` in `NEUTRAL`, empirical portfolio distribution data (real multi-asset holdings, tax profiles, and urgency regimes — **not fabricated test data**) is still required to validate whether `alpha_i` cutoffs (`0.40`, `0.70`) should be lowered (e.g., recalibrated to quantiles of `AdjSellScore`) or kept as-is with the `0.70` tier reserved for extreme intelligence-boosted sales.
2. **Explanation Text Verification:** Verify Section 21A `Reason_i` outputs never print contradictory reasons for negative contributions (`TAX-`, `OC-`, `ADJUSTED_RETURN-`).

### 2.7 Remaining Unresolved Items (DEC-A01)

1. **Section 14 `alpha_i`-Band Numeric Calibration (`UNRESOLVED BLOCKER`):** Insufficient empirical portfolio data in repo; preserved as an explicit production calibration blocker.
2. **Functional Co-Signatures:** Finance and Head of Quantitative Research independent co-signatures are not recorded here; policy is recorded strictly under `2026-12-02` Project Owner delegation.

### 2.8 Governance Attribution (DEC-A01)

| Role / Authority | Source / Scope | Status (2026-12-02) |
|---|---|---|
| **Project Owner (Delegated Decision)** | Explicit `2026-12-02` delegation to select conservative, internally consistent policy choices | **SELECTED (2026-12-02):** Interpretation A (`Higher SellScore -> sell first`; `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`). (`alpha_i`-band calibration preserved as unresolved blocker.) |
| **Head of Quantitative Research** | Register Matrix ([`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 303) | **Not independently co-signed** (co-sign-off / `alpha_i` calibration review recommended before production rollout). |
| **Finance Lead / Authorized Finance Signatory** | Register Status Line ([`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 64) | **Not independently co-signed** (co-sign-off recommended before production rollout). |
| **Repository Code Owners (`@aaryaakhandwani`, `@swayamtalreja`, `@onkardamal`)** | [`.github/CODEOWNERS`](../../.github/CODEOWNERS) | PR review/merge approval required per branch protection. |

---

## 3. DEC-J01: Input Convention Standardization (Drawdown, Tax Rate, Horizon)

### 3.1 Source-Backed Facts & Baseline History

- **Recorded Decision Status:** **Owner-Delegated Decision Recorded (2026-12-02)** — strict engine-boundary `[0.0, 1.0]` decimal standardization + annualized horizon parity. Independent Data Engineering, Finance, and Quant co-signatures are not claimed here.
- **Historical Baseline (`origin/main` `00478c7`):** Prior to this `2026-12-02` delegated decision, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 20, 295), [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 7, 639, 754), and [`phase-2-foundations.md`](phase-2-foundations.md) (lines 33, 47) recorded `DEC-J01` as `PENDING` and **`YES — Blocker for Engine Inputs`**.
- **Foundations Caveat ([`phase-2-foundations.md`](phase-2-foundations.md) lines 19, 47, 54, 58; [`src/liquidation/factors.py`](../../src/liquidation/factors.py) lines 79–84):**
  - `RISK`, `TAX`, and `OPPORTUNITY_COST` in `FactorTable` were provisional until `DEC-J01` locked drawdown sign, tax-rate unit, and horizon conventions, because min-max normalization must be recomputed from consistent composites rather than rescaled post-hoc.
- **Specification Text Directly Observed in [`finance/liquidation engine _slight imporve (1).pdf`](<../../finance/liquidation engine _slight imporve (1).pdf>):**
  - **Section 3 (p. 1):** `μ_i = expected return (future, annualized or consistent horizon)`, `σ_i = volatility`, `DD_i = max drawdown`, `T_i = tax rate (effective rate on realized gain)`.
  - **Section 5 (p. 2):** `Tax_i = max(0, G_i) × T_i`, `OC_i = μ_i × V_i`, `AdjReturn_i = μ_i × (1 − LP_i)`, `Risk_i = 0.5 × σ_i + 0.5 × DD_i`.
  - **Section 19 (p. 7):** `If |W_i − TargetWeight_i| > RebalanceThreshold (e.g., 5–10 percentage points)` while `W_i` and `TargetWeight_i` are `[0.0, 1.0]` decimals.
- **Phase 1 Codebase Facts (`origin/main` `00478c7`):**
  - [`src/liquidation/schemas.py`](../../src/liquidation/schemas.py) left `max_drawdown` unbounded/signed, `tax_rate >= 0.0` (no `<= 1.0`), and `rebalance_threshold >= 0.0` (no `<= 1.0`), while locking `target_weight` and target weight maps to `[0.0, 1.0]`.
  - Phase 1 permissive tests in [`tests/liquidation/test_schemas.py`](../../tests/liquidation/test_schemas.py) (lines 141–149, 371–374), [`tests/liquidation/test_calculations.py`](../../tests/liquidation/test_calculations.py) (lines 47–48, 79–81), and [`tests/liquidation/test_factors.py`](../../tests/liquidation/test_factors.py) (lines 132–137) documented that permissive behavior as temporary pending `DEC-J01`.

### 3.2 Selected Policy & Grounded Historical Framing

#### Selected Policy (Owner-Delegated Decision, 2026-12-02)

1. **`max_drawdown` (`DD_i`):** Non-negative decimal magnitude in **`[0.0, 1.0]`** at the engine boundary (`0.25` for 25% drawdown). Negative values (`< 0.0`) and values `> 1.0` are rejected at engine validation; any upstream data feeds that emit negative drawdowns must be converted by **caller / Data Engineering ETL** before invoking the engine.
2. **`tax_rate` (`T_i`):** Strict decimal fraction in **`[0.0, 1.0]`** (`0.15` for 15%). Percentage-point values (`> 1.0`, e.g., `15.0`) are **rejected at the engine boundary**; no silent `/ 100` heuristic conversion is permitted.
3. **`rebalance_threshold`:** Strict decimal fraction in **`[0.0, 1.0]`** (`0.05` for 5 percentage points), matching `W_i` and `TargetWeight_i` `[0.0, 1.0]` bounds. Percentage-point values (`> 1.0`, e.g., `5.0`) are **rejected at the engine boundary**.
4. **`expected_return` (`mu_i`) & `volatility` (`sigma_i`):** **Annualized decimals on the same documented horizon across all 7 `AssetType`s** (`stock`, `MF`, `gold`, `FD`, `bond`, `real_estate`, `cash`), ensuring scale and sign parity in `Risk = 0.5 * sigma_i + 0.5 * DD_i`, `OC = mu_i * V_i`, `AdjReturn = mu_i * (1 - LP_i)`, and `DEC-H01`.

*(Note on `PortfolioAsset` / `RebalanceInfo` backward compatibility in code: this strict `[0.0, 1.0]` enforcement is implemented cleanly at the engine/policy validation boundary and/or schema update in the implementation PR with updated tests replacing the Phase 1 temporary permissive assertions.)*

#### Grounded Proposal Evaluated

Matches the strict-decimal proposal in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 288–294) and closes `RQ-J01-1` (`expected_return` horizon) and `RQ-J01-2` (negative drawdown ETL ownership) consistently.

### 3.3 Consequences

1. **Prevents Silent Rebalance Failure (`rebalance_threshold`, Analysis):** Rejecting `rebalance_threshold > 1.0` eliminates the bug where `5.0` compared against `|W_i - TargetWeight_i| <= 1.0` would silently never trigger.
2. **Prevents `Risk` Sign Inversion (`max_drawdown`, Source-Backed + Proof):** Rejecting negative `DD_i` ensures `0.5 * sigma_i + 0.5 * DD_i` is monotonically non-decreasing in both volatility and drawdown magnitude, avoiding the non-invertible distortion proven for mixed-sign `Risk` composites (e.g., Asset A `(sigma=0.30, DD=0.10)` vs. Asset B `(sigma=0.10, DD=0.30)` tying at `0.20` under positive `DD` vs. diverging to `+0.10` and `-0.10` under negative `DD`).
3. **Eliminates Cross-Asset Unit/Horizon Mixing:** Rejecting `tax_rate > 1.0` and standardizing `mu_i` / `sigma_i` to annualized decimals prevents `100x` or horizon-ratio corruption in `TAX_norm`, `OPPORTUNITY_COST_norm`, `ADJUSTED_RETURN_norm`, and `DEC-H01`.
4. **Rejects Ambiguous `/ 100` Heuristics:** Strict `[0.0, 1.0]` rejection avoids misclassifying `0.5` (`0.5%` vs `50%`) or `1.0` (`1%` vs `100%`).

### 3.4 Implementation Dependencies

1. **Engine Boundary / Schema Validation ([`src/liquidation/schemas.py`](../../src/liquidation/schemas.py) & [`src/liquidation/calculations.py`](../../src/liquidation/calculations.py)):** Enforce `[0.0, 1.0]` on `max_drawdown`, `tax_rate`, and `rebalance_threshold` (under the `DEC-J01` policy / schema contract).
2. **Caller / ETL Responsibility:** Upstream feeds providing negative `max_drawdown` or percentage-scale `tax_rate` / `rebalance_threshold` must convert them in ETL prior to calling the engine.
3. **Factor Preparation ([`src/liquidation/factors.py`](../../src/liquidation/factors.py)):** `RISK`, `TAX`, and `OPPORTUNITY_COST` in `FactorTable` become valid scoring inputs once inputs satisfy `DEC-J01`.

### 3.5 Test Implications

- Update the temporary Phase 1 permissive tests ([`test_schemas.py`](../../tests/liquidation/test_schemas.py) lines 141–149, 371–374; [`test_calculations.py`](../../tests/liquidation/test_calculations.py) lines 47–48, 79–81; [`test_factors.py`](../../tests/liquidation/test_factors.py) lines 132–137) in the Phase 2 implementation PR to assert strict `[0.0, 1.0]` rejection of `max_drawdown < 0` / `> 1`, `tax_rate > 1`, and `rebalance_threshold > 1`.
- Add dedicated `DEC-J01` verification tests covering boundary values (`0.0`, `1.0`), rejection of negative drawdowns and percentage-point inputs (`15.0`, `5.0`), and `FactorTable` recomputation consistency.

### 3.6 Validation & Data Requirements

1. **Operational ETL Verification (Required Before Production Data Integration):** Data Engineering must verify all upstream asset feeds (`stock`, `MF`, `gold`, `FD`, `bond`, `real_estate`, `cash`) emit:
   - `max_drawdown` converted to non-negative `[0.0, 1.0]` magnitude,
   - `tax_rate` and `rebalance_threshold` in `[0.0, 1.0]` decimal units,
   - `expected_return` and `volatility` in annualized decimal units on the same horizon, and
   - documented scale for `liquidity` (`L_i`, whose Spec Section 3 bounds were omitted).

### 3.7 Remaining Unresolved Items (DEC-J01)

1. **Upstream Feed ETL Audit:** Operational verification of live external data feeds remains an integration prerequisite before production deployment (the repository contains no live feed adapters).
2. **Adjacent `L_i` Domain Bounds:** Spec Section 3 leaves `L_i ∈ ` blank; `min_max_normalize` handles any consistent positive scale across assets, while Data Engineering should document `L_i` units alongside `DEC-J01` feeds.
3. **Functional Co-Signatures:** Data Engineering, Finance, and Quantitative Research independent co-signatures are not claimed here; policy is recorded strictly under `2026-12-02` Project Owner delegation.

### 3.8 Governance Attribution (DEC-J01)

| Role / Authority | Source / Scope | Status (2026-12-02) |
|---|---|---|
| **Project Owner (Delegated Decision)** | Explicit `2026-12-02` delegation to select conservative, internally consistent policy choices | **SELECTED (2026-12-02):** Strict `[0.0, 1.0]` engine-boundary decimals (`max_drawdown` non-negative with negative upstream feeds converted by Data Engineering ETL; `tax_rate` and `rebalance_threshold` rejecting `> 1.0`; `expected_return` and `volatility` annualized decimals on same horizon). |
| **Data Engineering Lead** | Register Matrix ([`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 313) | **Not independently co-signed** (ETL conversion & feed audit required before live feed integration). |
| **Finance Lead / Authorized Finance Signatory** | Register Status Line ([`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 295) | **Not independently co-signed** (co-sign-off recommended before production rollout). |
| **Repository Code Owners (`@aaryaakhandwani`, `@swayamtalreja`, `@onkardamal`)** | [`.github/CODEOWNERS`](../../.github/CODEOWNERS) | PR review/merge approval required per branch protection. |

---

## 4. Cross-Decision Summary & Preserved Production Blocker

| Item | Status (2026-12-02) | Summary |
|---|---|---|
| **`DEC-A01`** | **Owner-Delegated Decision Recorded (2026-12-02)** | Interpretation A; higher `SellScore` = sell first; signs `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`. |
| **`DEC-J01`** | **Owner-Delegated Decision Recorded (2026-12-02)** | Strict engine-boundary `[0.0, 1.0]` decimals (`max_drawdown` non-negative, negative feeds converted by ETL; `tax_rate` and `rebalance_threshold` reject `> 1.0`; `expected_return` & `volatility` annualized decimals on same horizon). |
| **Section 14 `alpha_i`-Band Numeric Recalibration** | **UNRESOLVED BLOCKER (Insufficient Evidence)** | Under `DEC-A01` Interpretation A, `BaseSellScore_i` spans `[-0.40, +0.60]` in `NEUTRAL`. Empirical portfolio data is required to calibrate `alpha_i` cutoffs without fabricating business data; engineering uses Spec v1.0 `(0.70, 0.40)` only as a configurable baseline. |
| **`DEC-B01`–`DEC-I01`** | **See Companion Feature Branch PR** | Recommendations and defensible defaults documented and implemented in the companion Smart Liquidation Phase 2 engine PR. |
