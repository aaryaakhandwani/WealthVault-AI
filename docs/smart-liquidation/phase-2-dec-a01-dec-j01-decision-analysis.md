# Smart Liquidation Engine — Phase 2 Policy Decision Analysis: DEC-A01 & DEC-J01

> [!IMPORTANT]
> **OWNER DECISION RECORDED (2026-12-01) — SCOPED RECORD ONLY; NO SCORING CODE IMPLEMENTED HERE.**
> On **2026-12-01**, the **Project Owner** approved the recommended policies for `DEC-A01` and `DEC-J01` as recorded in this document (no Finance, Quantitative Research, or Data Engineering co-signature is claimed here).
> - **`DEC-A01` (Project Owner Approved, 2026-12-01):** Interpretation A; higher `SellScore` means sell first; factor signs are `LIQUIDITY` `+`, `RISK` `+`, `TAX` `-`, `LOSS_PROBABILITY` `+`, `OPPORTUNITY_COST` `-`, `ADJUSTED_RETURN` `-`.
> - **`DEC-J01` (Project Owner Approved, 2026-12-01):** Strict engine-boundary decimals — `max_drawdown` as non-negative magnitude `[0, 1]` with upstream negative feeds converted by Data Engineering ETL; `tax_rate` and `rebalance_threshold` in `[0, 1]` with percentage-point values rejected at the engine boundary; `expected_return` and `volatility` as annualized decimals on the same documented horizon across asset types.
> - **Remaining Blockers & Scope:** Section 14 `alpha_i`-band numeric recalibration remains **PENDING**, and `DEC-B01` through `DEC-I01` remain **PENDING**. **No scoring code, schema change, or test change is implemented in this PR** because `DEC-B01`, `DEC-B02`, and the `alpha_i`-band recalibration remain blockers to Phase 2 scoring implementation.

---

## Document Metadata & Source Baseline

- **Target Decisions:** `DEC-A01` (SellScore directionality and factor contribution signs) and `DEC-J01` (Input convention standardization: drawdown, tax rate, horizon)
- **Decision Status (as of 2026-12-01):** `DEC-A01` and `DEC-J01` have **Project Owner approval recorded on 2026-12-01** (scoped as defined below; Finance, Quant, and Data Engineering co-signatures are not recorded here). Section 14 `alpha_i`-band numeric recalibration and `DEC-B01` through `DEC-I01` remain **PENDING**.
- **Base Repository Revision:** `origin/main` at commit `e2c9a77f21f36a56f347b5170d2e24385fdc4fcf` (includes merged PR #4, PR #5, PR #6, and PR #7; PR #8 on `fix/phase-2-foundations-hardening` is excluded and untouched)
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
| **Source-Backed Fact** | Directly verified in the PDF specification, repository documentation, or `src/` / `tests/` code on `origin/main` (`e2c9a77`). |
| **Owner-Approved Decision (2026-12-01)** | Policy choice explicitly approved by the Project Owner on `2026-12-01` and recorded here without altering repository code or claiming Finance/Quant/Data Engineering co-signature. |
| **Grounded Option (Historical Candidate)** | An option or interpretation explicitly stated in `phase-2-business-decisions.md` or `phase-2-stakeholder-decision-review.md` as evaluated prior to decision. |
| **Decision Framing (Analytical Structure)** | Reviewer-structured framing of sub-choices implied by unresolved questions in the register or PDF, retained as decision context. |
| **Analysis / Reviewer Observation** | Mathematical derivation, dependency trace, or inconsistency identified by inspecting the specification and code together. |
| **Open Question / Unresolved Ambiguity** | A remaining gap, blocker (such as `alpha_i`-band numeric recalibration), or cross-team governance item not closed by the Project Owner decision alone. |

---

## 1. Executive Summary: Why DEC-A01 and DEC-J01 Gate Phase 2 Scoring

`DEC-J01` and `DEC-A01` sit at the two boundaries of the policy-independent Phase 2 factor pipeline implemented in [`src/liquidation/factors.py`](../../src/liquidation/factors.py):

1. **Upstream Input Boundary (`DEC-J01` — Project Owner Approved 2026-12-01):** At the `origin/main` baseline (`e2c9a77`), [`compute_derived_metrics`](../../src/liquidation/calculations.py) and [`prepare_factors`](../../src/liquidation/factors.py) pass Phase 1 inputs straight through without unit conversions or drawdown sign adjustments, leaving `RISK`, `TAX`, and `OPPORTUNITY_COST` in `FactorTable` provisional ([`phase-2-foundations.md`](phase-2-foundations.md)). Under the **Project Owner decision recorded on 2026-12-01**, `DEC-J01` locks strict engine-boundary decimal conventions (`max_drawdown` non-negative `[0, 1]` with negative upstream feeds converted by Data Engineering ETL; `tax_rate` and `rebalance_threshold` in `[0, 1]` with percentage-point inputs rejected at the engine boundary; `expected_return` and `volatility` as annualized decimals on the same documented horizon across asset types).
2. **Downstream Scoring Boundary (`DEC-A01` — Project Owner Approved 2026-12-01):** Once `FactorTable` produces normalized `[0.0, 1.0]` columns and `FactorWeights` supplies non-negative weights, computing `BaseSellScore_i` requires a signed linear combination. Under the **Project Owner decision recorded on 2026-12-01**, `DEC-A01` selects **Interpretation A**, confirms that higher `SellScore` means **sell first**, and fixes factor signs as `LIQUIDITY` `+`, `RISK` `+`, `TAX` `-`, `LOSS_PROBABILITY` `+`, `OPPORTUNITY_COST` `-`, `ADJUSTED_RETURN` `-`.

Per [`phase-2-foundations.md`](phase-2-foundations.md) ("Smallest next step"), resolving `DEC-A01` and `DEC-J01` is necessary for the `SellScore` component, but **not sufficient on its own**: **`DEC-B01`** (regime weight normalization), **`DEC-B02`** (urgency weight adjustment and `w_E = 0` interaction with `OC`), and **Section 14 `alpha_i`-band numeric recalibration** remain **PENDING** blockers. Accordingly, **no scoring code is implemented** in this PR.

---

## 2. DEC-A01: SellScore Directionality and Factor Contribution Signs

### 2.1 Source-Backed Facts & Baseline History

- **Recorded Owner Decision (2026-12-01):** **Project Owner Approved** — uses **Interpretation A**; higher `SellScore` means **sell first**; 6-factor signs are `LIQUIDITY` `+` (`+1`), `RISK` `+` (`+1`), `TAX` `-` (`-1`), `LOSS_PROBABILITY` `+` (`+1`), `OPPORTUNITY_COST` `-` (`-1`), `ADJUSTED_RETURN` `-` (`-1`). No Finance or Quantitative Research co-signature is recorded here.
- **Historical Baseline Status (`origin/main` `e2c9a77`):** In [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 20, 64), [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 7, 119, 744), and [`phase-2-foundations.md`](phase-2-foundations.md) (lines 33, 37), `DEC-A01` was recorded as `PENDING` prior to this Project Owner decision; those baseline documents and `PolicyRegistry` on `main` are not modified in this PR.
- **Blocker Status:** Matrix classification in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (line 303) was **`YES — Direct Blocker for Scoring`**. With the Project Owner's `DEC-A01` decision recorded, scoring implementation remains blocked until **`DEC-B01`**, **`DEC-B02`**, and **Section 14 `alpha_i`-band numeric recalibration** are resolved (`phase-2-foundations.md` line 58).
- **Specification Text Directly Observed in [`finance/liquidation engine _slight imporve (1).pdf`](<../../finance/liquidation engine _slight imporve (1).pdf>):**
  - **Section 7 (Base Weights, p. 2):** Lists `w_L = 0.25 (Liquidity)`, `w_R = 0.20 (Risk)`, `w_T = 0.15 (Tax)`, `w_P = 0.15 (Loss probability)`, `w_OC = 0.15 (Opportunity cost)`, and `w_E = 0.10 (Adjusted return, negative in score)`. Only `w_E` carries the parenthetical `(negative in score)`.
  - **Section 11 (Core Sell Score, p. 3):** States `Higher SellScore_i -> more attractive to sell.` Displays six terms on separate lines: `( w_L × L_i_norm )`, `( w_R × Risk_i_norm )`, `( w_T × Tax_i_norm )`, `( w_P × LP_i_norm )`, `( w_OC × OC_i_norm )`, and `− ( w_E × AdjReturn_i_norm )`. Visually in the PDF, only the `AdjReturn_i_norm` term has an explicit minus sign while the `+` signs between the preceding five parenthesized terms are omitted in the PDF layout (`phase-2-business-decisions.md` line 47 transcribes those five terms as positive `+`).
  - **Section 15.1 (Sort Order, p. 5) — directly verified in PDF:** Within each bucket (`Non-STABLE` then `STABLE`), eligible assets are sorted by: `AdjSellScore_i (desc)`, then `L_i_norm (desc)`, then **`Tax_i_norm (asc)`**.
  - **Section 17 / 17.1 (Single Asset Optimization, p. 6–7):** Defines `SingleScore_i` with `(w_L × L_i_norm)`, `(w_T × Tax_i_norm)`, `(w_R × Risk_i_norm)`, `− (w_E × AdjReturn_i_norm)`, selects `i* = argmin_i SingleScore_i`, and overrides when `SingleCost + delta < MultiCost` (where `MultiCost` is the `SellAmount_i`-weighted average `SellScore`). This is tracked under `DEC-E01`.
  - **Section 21A (Explanation Engine, p. 8):** Explicitly writes `Tax contribution = w_T × Tax_i_norm`, `OC contribution = w_OC × OC_i_norm`, and `AdjReturn contribution = − w_E × AdjReturn_i_norm` (only `AdjReturn` is negative). It also specifies: `"Ensure no contradictory or trivial factors are mentioned"` and ignores contributions with `magnitude < epsilon` (e.g., `0.02`).
  - **Section 23 (Core Principle, p. 9):** States:
    `Decision = Future Potential (AdjReturn) − Risk − Liquidity cost − Tax impact − Constraints (lock-ins, churn rules) ± Market condition ± Urgency`.
- **Phase 1 & Phase 2 Codebase Facts:**
  - [`phase-1.md`](phase-1.md) Section 6 item 1 defers `Final SellScore Formula & Tax/Opportunity-Cost Signs (Sections 11 & 23)` to Phase 2.
  - [`src/liquidation/calculations.py`](../../src/liquidation/calculations.py):
    - `calculate_tax` computes `max(0.0, G) * T` (non-negative tax liability; losses yield `0.0`, no tax credit by default per Spec Section 5).
    - `calculate_opportunity_cost` computes `mu * V` (signed expected value change if held; negative when `mu < 0`).
  - [`src/liquidation/factors.py`](../../src/liquidation/factors.py): `prepare_factors` min-max normalizes all 6 factors to `[0.0, 1.0]` with missing/constant/single values mapped to `0.5`, applying no signs or weights.
  - [`src/liquidation/weights.py`](../../src/liquidation/weights.py): `FactorWeights` rejects negative weights (`< 0.0`). Both the module docstring and [`phase-2-foundations.md`](phase-2-foundations.md) (line 17) state this assumes signs are applied elsewhere and **must be revisited if `DEC-A01` encodes signs inside weights**.
  - [`src/liquidation/policy.py`](../../src/liquidation/policy.py): `PolicyRegistry.require(DecisionId.DEC_A01)` raises `PolicyNotConfiguredError` unless explicitly supplied; no default exists.
  - [`tests/liquidation/test_policy.py`](../../tests/liquidation/test_policy.py) (`TestNoDefaultsGuards`, lines 196–199) guards against exposing any attribute containing `DEFAULT`, `REGIME_WEIGHTS`, `SIGN`, or `THRESHOLD` on `src.liquidation`.
  - [`docs/smart-liquidation/phase-2-test-plan.md`](phase-2-test-plan.md): `test_sell_score_calculation_invariants` (line 43) is tagged **`Requires Approval (DEC-A01 signs)`**; `test_factor_contributions_sum_integrity` (line 52) and `test_explain_contribution_reconciliation` (line 92) require contribution sums to reconcile within `1e-9`.

### 2.2 Owner-Selected Policy & Grounded Historical Options

#### Recorded Policy Choice (Project Owner Approved, 2026-12-01)

$$\text{SellScore}_i = + w_L L_{\text{norm}} + w_R \text{Risk}_{\text{norm}} + w_P LP_{\text{norm}} - w_T \text{Tax}_{\text{norm}} - w_{OC} OC_{\text{norm}} - w_E \text{AdjReturn}_{\text{norm}}$$

- **Selected Option:** **Interpretation A** (Tax and Opportunity Cost penalize selling).
- **Directionality:** Higher `SellScore_i` / `AdjSellScore_i` means **more attractive to sell / sell first**.
- **Confirmed 6-Factor Sign Vector:** `LIQUIDITY` `+1` (`+`), `RISK` `+1` (`+`), `TAX` `-1` (`-`), `LOSS_PROBABILITY` `+1` (`+`), `OPPORTUNITY_COST` `-1` (`-`), `ADJUSTED_RETURN` `-1` (`-`).

#### Grounded Candidate Options Evaluated (Historical Register Record)

From [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 53–58) and [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 127–134):

1. **Interpretation A — Tax & Opportunity Cost Penalize Selling (labeled "Economically Rational" in register; selected by Project Owner on 2026-12-01):**
   $$\text{SellScore}_i = + w_L L_{\text{norm}} + w_R \text{Risk}_{\text{norm}} + w_P LP_{\text{norm}} - w_T \text{Tax}_{\text{norm}} - w_{OC} OC_{\text{norm}} - w_E \text{AdjReturn}_{\text{norm}}$$
   - High realized-gain tax and high expected opportunity cost reduce `SellScore_i`, protecting those assets from liquidation.
2. **Interpretation B — Section 11 Literal (not selected):**
   $$\text{SellScore}_i = + w_L L_{\text{norm}} + w_R \text{Risk}_{\text{norm}} + w_T \text{Tax}_{\text{norm}} + w_P LP_{\text{norm}} + w_{OC} OC_{\text{norm}} - w_E \text{AdjReturn}_{\text{norm}}$$
   - Matches Section 11 (as transcribed in the register) and Section 21A literally: higher `Tax_norm` and higher `OC_norm` increase `SellScore_i`, prioritizing high-tax and high-`mu * V` assets for sale.
3. **Interpretation C — Inverted `SellScore` Minimization (not selected):**
   - `SellScore` is defined as retention desirability (higher = keep), so the engine minimizes `SellScore` when liquidating rather than maximizing it.

#### Decision Framing & Mathematical Context (Retained Evidence)

The following analytical checks explain why Interpretation A requires explicit downstream follow-up on Section 14 `alpha_i` thresholds and Section 21A explanations:

- **Framing A1 — Sign Vector Across All Six Factors (Resolved by Owner Decision):** Rather than confirming only `Tax_i_norm` and `OC_i_norm`, the Project Owner decision explicitly fixes all six signs: `LIQUIDITY` `+`, `RISK` `+`, `TAX` `-`, `LOSS_PROBABILITY` `+`, `OPPORTUNITY_COST` `-`, `ADJUSTED_RETURN` `-` (addressing `RQ-A01-1` in [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md)).
- **Framing A2 — Tax-Loss Harvesting Compatibility Check (Analysis):** Under Spec Section 5 / [`calculations.py`](../../src/liquidation/calculations.py) (`Tax_i = max(0, G_i) * T_i`), all assets with unrealized losses ($G_i \le 0$) receive `Tax_i = 0.0`. Under the selected Interpretation A (`- w_T * Tax_norm`), loss-making assets receive `-0.0` (unpenalized) while high-tax gain assets are penalized by `-w_T`. (Active tax-loss bonus differentiation among losses would require a separate future policy change to `Tax_i` itself.)
- **Framing A3 — Alignment with Section 15.1 Tie-Breaker (Analysis):** Direct inspection of PDF Section 15.1 (p. 5) shows the sort tie-breaker is `Tax_i_norm (asc)` (preferring lower tax when `AdjSellScore` and `L_i_norm` tie), which is consistent with Interpretation A (`- w_T * Tax_norm`).

### 2.3 Consequences

| Dimension | Interpretation A (`-Tax`, `-OC`) | Interpretation B (`+Tax`, `+OC`, Sec 11/21A literal) | Interpretation C (Minimize `SellScore`) |
|---|---|---|---|
| **Tax Efficiency & Fiduciary Behavior** | **Source-backed (register):** Protects high-gain/high-tax assets; aligns with wealth management fiduciary standards and Section 15.1 `Tax_i_norm (asc)` tie-breaker *(analysis)*. | **Source-backed (register):** Severe tax inefficiency — liquidates highest-tax-liability assets before zero-tax assets, triggering unnecessary capital gains tax. | Depends on full sign convention of retention score; if signs match Sec 23 (`+AdjReturn, -Risk, -Liquidity cost, -Tax`), aligns with retention value. |
| **Opportunity Cost (`OC = mu * V`) Behavior** | *(Analysis)* Protects large positions with high positive expected return (`mu * V`), while depreciating positions (`mu < 0`) receive `OC_norm = 0.0` (least protected). | *(Analysis)* Penalizes holding large, high-return positions by pushing them to the top of the sell queue. | Must be inverted consistently with all other factors. |
| **Score Range & Section 14 `alpha_i` Band Reachability** | *(Analysis — pure arithmetic)* Under Sec 7 base weights (`NEUTRAL`, `TU > 7`), positive weights sum to `w_L + w_R + w_P = 0.60` and negative weights sum to `w_T + w_OC + w_E = 0.40`. Thus `BaseSellScore_i` lies strictly in **`[-0.40, +0.60]`**. Even with max `+0.15` intelligence overlay (`DEC-C01`), `AdjSellScore_i <= +0.75`. Under `RISK_OFF` normalized weights (`DEC-B01` Interpretation A: `w_L + w_R + w_P ≈ 0.6957`), `BaseSellScore_i <= +0.6957`. Hence the Section 14 `>= 0.70` (`alpha_i = 0.70`) band is **unreachable** from `BaseSellScore` alone in `NEUTRAL` (and in `RISK_OFF` without intelligence overlay). | *(Analysis — pure arithmetic)* Under Sec 7 base weights, positive weights sum to `0.90` and negative weight is `0.10`, so `BaseSellScore_i` lies in **`[-0.10, +0.90]`**, making the `[0.40, 0.70)` and `>= 0.70` bands in Section 14 readily reachable. | **Source-backed (register):** Requires inverting all Section 15.1 sort orders, plus *(analysis)* Section 14 `alpha_i` thresholds, Section 12 overlay signs, and Section 17 override comparisons. |
| **Spec Consistency** | Contradicts literal text of Section 11 (as transcribed) and Section 21A (`+Tax`, `+OC`); aligns with Section 15.1 tie-breaker *(analysis)* and Section 23 concept. | Matches Section 11/21A; contradicts Section 23 (`- Tax impact`) and Section 15.1 `Tax_i_norm (asc)` *(analysis)*. | Contradicts Section 11's `"Higher SellScore_i -> more attractive to sell"`. |
| **Explanation Engine (Sec 21A)** | *(Analysis)* Negative contributions (`-w_T * Tax_norm`, `-w_OC * OC_norm`, `-w_E * AdjReturn_norm`) must be phrased without contradicting a sell action (e.g., citing `"Lower tax impact vs alternatives"` when `Tax_norm` is small, or filtering out offsetting retention penalties). | Literal Section 21A formulas apply, but explaining `"Sell because higher tax"` would directly contradict typical client expectations. | Requires rewriting Section 21A attribution direction. |

### 2.4 Implementation Dependencies

1. **`PolicyRegistry` Gate ([`src/liquidation/policy.py`](../../src/liquidation/policy.py)):** Any future Phase 2 `SellScore` calculator must call `PolicyRegistry.require(DecisionId.DEC_A01)` and fail with `PolicyNotConfiguredError` if absent.
2. **`FactorWeights` Validation ([`src/liquidation/weights.py`](../../src/liquidation/weights.py)):** Currently enforces non-negative weights (`>= 0.0`). Because the approved **Interpretation A** encodes signs via factor signs $s_k \in \{+1, -1\}$ (`LIQUIDITY` `+`, `RISK` `+`, `TAX` `-`, `LOSS_PROBABILITY` `+`, `OPPORTUNITY_COST` `-`, `ADJUSTED_RETURN` `-`), `FactorWeights` non-negativity remains compatible as-is.
3. **Remaining Prerequisite Co-Blockers for `SellScore` Implementation (`phase-2-foundations.md` line 58):** Although `DEC-A01` and `DEC-J01` have Project Owner approval recorded on `2026-12-01`, **no scoring code is being implemented yet** because **`DEC-B01`** (regime weight normalization), **`DEC-B02`** (urgency adjustment / `w_E = 0` behavior), and **Section 14 `alpha_i`-band numeric recalibration** remain unresolved blockers.
4. **Downstream Dependent Decisions:**
   - **`DEC-B02` (per register):** Residual return sensitivity through `OC` (`- w_OC * OC_norm` under Interpretation A) remains pending `DEC-B02` approval.
   - **`DEC-E01` (reviewer-observed in review pack):** Proposed `SingleScore` and `MultiScore` must align with `AdjSellScore` directionality ("higher = sell first" under Interpretation A) once `DEC-E01` is resolved.
   - **`DEC-C01` / `DEC-D01` (analysis):** Context overlay terms remain pending; higher `AdjSellScore` = sell first is consistent with their sign direction.
   - **`DEC-F01` / Section 14 `alpha_i` Calibration (analysis — STILL PENDING):** Because Interpretation A caps `BaseSellScore_i` at `+0.60` under Section 7 base weights (`[-0.40, +0.60]`), **numeric recalibration of Section 14's `alpha_i` bands (`>= 0.70`, `0.40 <= x < 0.70`, `< 0.40`) remains PENDING** before allocation/scoring code can ship.

### 2.5 Test Implications

- **No Test Files Modified Here:** Per documentation-only scope and remaining `DEC-B01` / `DEC-B02` / `alpha_i`-recalibration blockers, no tests in `tests/liquidation/` are modified in this PR.
- **Gated Scenario in [`phase-2-test-plan.md`](phase-2-test-plan.md):** `test_sell_score_calculation_invariants` (line 43) remains gated until `DEC-B01`, `DEC-B02`, and `alpha_i`-band recalibration also clear and scoring implementation begins.
- **Confirmed Invariants That Must Hold Once Scoring Is Implemented:**
  - `test_factor_contributions_sum_integrity`: $\sum_k C_{i,k}$ must equal `BaseSellScore_i` within `1e-9` (using [`check_contribution_reconciliation`](../../src/liquidation/scoring_utils.py)).
  - `test_explain_contribution_reconciliation`: `TotalSellScore_i == sum(BaseContributions) + Delta_intelligence` within `1e-9`.
  - `test_explain_no_fabricated_factors` and `test_explanation_top_contributors_filter`: rank by $|\text{contribution}|$ and ignore $|\text{contribution}| < 0.02$ without contradictory wording.
- **Guard Tests in [`tests/liquidation/test_policy.py`](../../tests/liquidation/test_policy.py):** `TestNoDefaultsGuards` remains untouched and passing.
- **Future Test Coverage Needed When Scoring Unblocks:** Parameterized tests verifying Interpretation A sign polarity (`TAX-`, `OC-`, `ADJUSTED_RETURN-`, `LIQUIDITY+`, `RISK+`, `LOSS_PROBABILITY+`), tie-breaker consistency with Section 15.1, and `AdjSellScore` distribution against the recalibrated Section 14 `alpha_i` bands.

### 2.6 Validation & Data Requirements

With the Project Owner decision recorded on `2026-12-01` for `DEC-A01` (Interpretation A), the remaining data/validation work before scoring implementation is:

1. **Section 14 `alpha_i`-Band Calibration Data (PENDING):** Run portfolio simulations using Interpretation A (`BaseSellScore_i` in `[-0.40, +0.60]` under Section 7 base weights) alongside `DEC-B01`/`DEC-B02` candidates to determine recalibrated `alpha_i` band cutoffs (replacing or confirming `0.40` and `0.70`) and verify Section 17 `delta = 0.05` scale compatibility.
2. **Explanation Engine Sign-Off Rule:** Confirm how negative factor contributions (`-w_T * Tax_norm`, `-w_OC * OC_norm`, `-w_E * AdjReturn_norm`) should be rendered in Section 21A `Reason_i` text so explanations never contradict a sell recommendation.

### 2.7 Remaining Unresolved Items & Historical Ambiguities (DEC-A01)

1. **Section 14 `alpha_i`-Band Numeric Recalibration (PENDING — Direct Scoring Blocker):** Under Interpretation A, `BaseSellScore_i` in `NEUTRAL` is capped at `+0.60` (and `+0.6957` in `RISK_OFF` normalized), so the numeric recalibration of Section 14 `alpha_i` thresholds remains open and pending.
2. **Co-Blockers `DEC-B01` and `DEC-B02` (PENDING):** `SellScore` cannot be implemented until regime weight normalization (`DEC-B01`) and urgency adjustment (`DEC-B02`) are also decided.
3. **Retained Historical Ambiguities Addressed by Owner Choice (2026-12-01):**
   - *6-factor scope (`RQ-A01-1`):* Resolved by Project Owner selection of `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`.
   - *Tax-loss harvesting (`RQ-A01-2`):* Not selected; `Tax_i = max(0, G_i) * T_i` remains a non-negative tax-penalty factor (`TAX-`), matching Section 15.1 `Tax_i_norm (asc)`.
   - *Spec text discrepancy:* PDF Section 11/21A literal `+Tax`/`+OC` and Section 23 polarity mismatch are superseded for policy direction by the Project Owner's `DEC-A01` Interpretation A selection (and aligned with Section 15.1).
4. **Governance / Co-Signature Status:** Register matrix originally listed `Head of Quantitative Research` and status line listed `Finance` (`phase-2-stakeholder-decision-review.md` lines 98–100). This document records **Project Owner approval on 2026-12-01 only** and does not claim Finance or Quantitative Research co-signature.

### 2.8 Decision Attribution & Governance Record (DEC-A01)

| Role / Authority | Source / Scope | Status as of 2026-12-01 |
|---|---|---|
| **Project Owner** | Direct owner policy selection recorded in this analysis (`2026-12-01`) | **APPROVED (2026-12-01):** Interpretation A; higher `SellScore` = sell first; signs `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`. (`alpha_i`-band numeric recalibration remains **PENDING**.) |
| **Head of Quantitative Research** | Register Decision Status Summary Matrix (`Primary Stakeholder`, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 303) | **Not recorded here** (no Quant co-signature claimed in this PR). |
| **Finance Lead / Authorized Finance Signatory** | Register Per-Decision Approval Status ([`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 64) | **Not recorded here** (no Finance co-signature claimed in this PR). |
| **Repository Code Owners (`@aaryaakhandwani`, `@swayamtalreja`)** | [`.github/CODEOWNERS`](../../.github/CODEOWNERS) | PR review/merge approval required for merging repository updates. |

---

## 3. DEC-J01: Input Convention Standardization (Drawdown, Tax Rate, Horizon)

### 3.1 Source-Backed Facts & Baseline History

- **Recorded Owner Decision (2026-12-01):** **Project Owner Approved** — strict engine-boundary decimal conventions:
  - `max_drawdown` (`DD_i`): non-negative magnitude in `[0, 1]`, with upstream negative feeds converted by **Data Engineering ETL** prior to the engine boundary.
  - `tax_rate` (`T_i`) and `rebalance_threshold`: strict decimal fractions in `[0, 1]`, with percentage-point values **rejected at the engine boundary**.
  - `expected_return` (`mu_i`) and `volatility` (`sigma_i`): **annualized decimals on the same documented horizon across all asset types**.
  - No Data Engineering, Finance, or Quantitative Research co-signature is recorded here.
- **Historical Baseline Status (`origin/main` `e2c9a77`):** In [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 20, 295), [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 7, 639, 754), and [`phase-2-foundations.md`](phase-2-foundations.md) (lines 33, 47), `DEC-J01` was recorded as `PENDING` prior to this Project Owner decision; those baseline documents and schemas on `main` are not modified in this PR.
- **Blocker Status:** Matrix classification in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (line 313) was **`YES — Blocker for Engine Inputs`**. With the Project Owner's `DEC-J01` decision recorded, scoring implementation remains unstarted because **`DEC-B01`**, **`DEC-B02`**, and **Section 14 `alpha_i`-band numeric recalibration** remain unresolved blockers.
- **Foundations Caveat ([`phase-2-foundations.md`](phase-2-foundations.md) lines 19, 47, 54, 58; [`src/liquidation/factors.py`](../../src/liquidation/factors.py) lines 79–84):**
  - `RISK`, `TAX`, and `OPPORTUNITY_COST` columns (both raw and normalized) in `FactorTable` are **provisional**.
  - They carry unresolved drawdown sign, tax-rate unit, and horizon unit conventions unchanged from Phase 1.
  - When `DEC-J01` is decided, these columns can change meaning, and min-max normalization is **recomputed from a different composite rather than inverted or rescaled**.
  - `RISK`, `TAX`, and `OPPORTUNITY_COST` are only valid scoring inputs once `DEC-J01` fixes these conventions.
- **Specification Text Directly Observed in [`finance/liquidation engine _slight imporve (1).pdf`](<../../finance/liquidation engine _slight imporve (1).pdf>):**
  - **Section 3 (System Input, p. 1):** Defines `μ_i = expected return (future, annualized or consistent horizon)`, `σ_i = volatility`, `DD_i = max drawdown`, `T_i = tax rate (effective rate on realized gain)`. Note also `L_i ∈` and `LP_i ∈` omit explicit domain bounds after `∈`.
  - **Section 5 (Derived Variables, p. 2):**
    - `Tax_i = max(0, G_i) × T_i`
    - `OC_i = μ_i × V_i`
    - `AdjReturn_i = μ_i × (1 − LP_i)`
    - `Risk_i = 0.5 × σ_i + 0.5 × DD_i`
  - **Section 19 (Rebalancing Trigger, p. 7):** Defines `If |W_i − TargetWeight_i| > RebalanceThreshold (e.g., 5–10 percentage points)` without specifying whether the API field is decimal (`0.05`) or percentage points (`5.0`).
- **Phase 1 & Phase 2 Codebase Facts:**
  - [`phase-1.md`](phase-1.md) Section 5.1 (lines 93–97) documents that Phase 1 intentionally left `max_drawdown` sign/scale, `tax_rate` upper bound/unit, and `rebalance_threshold` upper bound/unit unlocked. Section 5.2 item 1 states the working assumption that `expected_return` uses a consistent horizon across all assets in a request.
  - [`src/liquidation/schemas.py`](../../src/liquidation/schemas.py):
    - `PortfolioAsset.max_drawdown`: `Optional[StrictFloat]` (no `>= 0` or `<= 1` bound; accepts negative numbers and values `> 1`).
    - `PortfolioAsset.tax_rate`: `Optional[StrictFloat]`, `ge=0.0` (no `<= 1.0` bound, no `/ 100` conversion).
    - `PortfolioAsset.expected_return`: `Optional[StrictFloat]` (finite real number; horizon unconstrained).
    - `PortfolioAsset.volatility`: `Optional[StrictFloat]`, `ge=0.0` (no `<= 1.0` bound; unit/horizon parity with `DD` not enforced).
    - `PortfolioAsset.target_weight`, `RebalanceInfo.asset_target_weights`, and `RebalanceInfo.asset_class_target_weights`: strictly validated to **`[0.0, 1.0]`** (decimals).
    - `RebalanceInfo.rebalance_threshold`: `Optional[StrictFloat]`, `ge=0.0` (no `<= 1.0` bound, no `/ 100` conversion).
  - [`src/liquidation/calculations.py`](../../src/liquidation/calculations.py): computes `Tax`, `OC`, `AdjReturn`, and `Risk` verbatim with no sign flipping or percentage-to-decimal conversion.
  - **Existing Phase 1 Tests Explicitly Locking Permissive Behavior Pending `DEC-J01`:**
    - [`tests/liquidation/test_schemas.py`](../../tests/liquidation/test_schemas.py): `test_unbounded_liquidity_and_unconfirmed_conventions_not_over_locked` (lines 141–149: asserts `max_drawdown=-0.25` and `tax_rate=15.0` are accepted); `test_rebalance_threshold_accepts_unconfirmed_percentage_point_units` (lines 371–374: asserts `rebalance_threshold=5.0` is accepted).
    - [`tests/liquidation/test_calculations.py`](../../tests/liquidation/test_calculations.py): `test_calculate_tax_does_not_auto_convert_or_cap_unconfirmed_units` (lines 47–48: `tax_rate=15.0`); `test_calculate_risk_preserves_formula_when_max_drawdown_negative` (lines 79–81: `max_drawdown=-0.10` yields `Risk=0.05`).
    - [`tests/liquidation/test_factors.py`](../../tests/liquidation/test_factors.py): `test_no_unit_conversion_or_sign_applied_to_raw_values` (lines 132–137).
  - **Test Plan Gap:** [`phase-2-test-plan.md`](phase-2-test-plan.md) has **zero scenarios** tagged `Requires Approval (DEC-J01)` (also noted in [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) lines 663, 706).

### 3.2 Owner-Selected Policy & Grounded Historical Framing

#### Recorded Policy Choice (Project Owner Approved, 2026-12-01)

The Project Owner approved strict **engine-boundary decimal** standardization across all `DEC-J01` inputs:

- **`max_drawdown` (`DD_i`):** Non-negative decimal magnitude in **`[0, 1]`**; any upstream feeds that emit negative drawdowns (e.g., `-0.25`) must be converted by **Data Engineering ETL** before reaching the engine boundary.
- **`tax_rate` (`T_i`):** Strict decimal fraction in **`[0, 1]`** (e.g., `0.15` for 15%); percentage-point values (e.g., `15.0`) are **rejected at the engine boundary** (no silent `/ 100` conversion).
- **`rebalance_threshold`:** Strict decimal fraction in **`[0, 1]`** (e.g., `0.05` for 5 percentage points); percentage-point values (e.g., `5.0`) are **rejected at the engine boundary**.
- **`expected_return` (`mu_i`) & `volatility` (`sigma_i`):** **Annualized decimals on the same documented horizon across all asset types** (`stock`, `MF`, `gold`, `FD`, `bond`, `real_estate`, `cash`).

#### Grounded Proposal & Framing Evaluated (Historical Register Record)

From [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 288–294) and [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 656–658), the register listed the strict-decimal candidate proposal that the Project Owner adopted and made explicit across the remaining sub-dimensions:

1. **Framing J1 — `max_drawdown` (`DD_i`) Sign & Conversion Ownership (Resolved by Owner Decision):** Engine boundary requires non-negative `[0, 1]` magnitude (`J1-A`), while upstream negative feeds are converted by Data Engineering ETL prior to ingestion (`J1-B` ETL ownership).
2. **Framing J2 — `tax_rate` (`T_i`) & `rebalance_threshold` Units & Bounds (Resolved by Owner Decision):** Strict `[0, 1]` decimals enforced at the engine boundary (`J2-A`), rejecting percentage-point values (`> 1.0`) rather than converting silently at the engine.
3. **Framing J3 — `expected_return` (`mu_i`) Horizon & Volatility (`sigma_i`) Parity (Resolved by Owner Decision):** Both `expected_return` and `volatility` are annualized decimals on the same documented horizon across all asset types (`J3-A` + `J3-C`), addressing `RQ-J01-1` and `Risk = 0.5 * sigma_i + 0.5 * DD_i` scale parity.

### 3.3 Consequences

1. **Silent Rebalance Trigger Failure (`rebalance_threshold`, Analysis):** In [`schemas.py`](../../src/liquidation/schemas.py), `PortfolioAsset.target_weight` and `RebalanceInfo` target weight maps are strictly `[0.0, 1.0]`, and `W_i = V_i / TotalPortfolio` is in `[0.0, 1.0]`. Consequently, `|W_i - TargetWeight_i|` is bounded in `[0.0, 1.0]`. If a caller passes `rebalance_threshold = 5.0` (interpreting Spec Section 19's `"5–10 percentage points"` literally) without conversion, `|W_i - TargetWeight_i| > 5.0` is **mathematically impossible** and rebalancing would silently never trigger.
2. **`Risk` Sign Inversion & Non-Invertible `RISK_norm` (`max_drawdown`, Source-Backed + Mathematical Proof):**
   - If `DD_i = -0.25` and `sigma_i = 0.20`, `calculate_risk` returns `0.5 * 0.20 + 0.5 * (-0.25) = -0.025`, causing assets with *larger* drawdowns to appear *less* risky.
   - As stated in [`phase-2-foundations.md`](phase-2-foundations.md) line 19, `RISK_norm` **cannot** simply be inverted or rescaled after the fact; it must be recomputed from `0.5 * sigma + 0.5 * DD`. *(Proof by counterexample — analysis):* Take Asset A (`sigma = 0.30`, `DD` magnitude `0.10`) and Asset B (`sigma = 0.10`, `DD` magnitude `0.30`). With positive `DD`, `Risk_A = 0.20` and `Risk_B = 0.20` (tied: both normalize to `0.5`). With negative `DD`, `Risk_A = +0.10` and `Risk_B = -0.10` (different: normalize to `1.0` and `0.0`).
3. **Cross-Asset Distortion in `TAX_norm` and `OPPORTUNITY_COST_norm` (Analysis):** Although uniform scaling across *all* assets in a request cancels out inside `min_max_normalize` for `Tax_norm` and `OC_norm`, any **mixed** feed (e.g., equities in decimals `0.15` alongside bonds/FDs in percentages `15.0`, or equities with annualized `mu` alongside FDs with total-to-maturity `mu`) corrupts relative min-max rankings by orders of magnitude (`100x` or horizon-ratio distortion).
4. **Impact on `DEC-H01` Confidence Score (Analysis):** Spec Section 20 computes `1 - variance(AdjReturn_i, LP_i, Risk_i)` over unnormalized derived quantities. If `expected_return` or `volatility` / `max_drawdown` are in inconsistent horizons or percentage units (`15.0` vs `0.15`), `variance` blows up and clamps `Confidence_i` to `0.0`.
5. **Why Heuristic Auto-Conversion (`/ 100` when `> 1.0`) Is Unsafe (Analysis):** Auto-dividing by `100` whenever a value exceeds `1.0` cannot distinguish `0.5` (meaning `0.5%` in a percentage feed vs `50%` in a decimal feed) or `1.0` (`1%` vs `100%`). Strict unit enforcement at schema/adapter boundaries avoids silent misinterpretation.

### 3.4 Implementation Dependencies

1. **Input Schemas ([`src/liquidation/schemas.py`](../../src/liquidation/schemas.py)):** Under the Project Owner's `DEC-J01` decision (`2026-12-01`), future schema hardening must enforce `[0.0, 1.0]` on `PortfolioAsset.max_drawdown`, `PortfolioAsset.tax_rate`, and `RebalanceInfo.rebalance_threshold` (rejecting percentage-point values and negative drawdowns at the engine boundary) and document the shared annualized decimal horizon for `expected_return` and `volatility`. **No schema edits are made in this PR** because Phase 2 implementation remains blocked by `DEC-B01`, `DEC-B02`, and `alpha_i`-band recalibration.
2. **Upstream ETL Responsibility (Data Engineering):** Upstream feeds that emit negative `max_drawdown` values must be converted to non-negative `[0, 1]` magnitude by **Data Engineering ETL** prior to calling the engine boundary.
3. **Derived Calculations ([`src/liquidation/calculations.py`](../../src/liquidation/calculations.py)) & Factor Preparation ([`src/liquidation/factors.py`](../../src/liquidation/factors.py)):** Once engine-boundary validation and ETL conversion are wired in a future implementation PR, `FactorTable` columns `RISK`, `TAX`, and `OPPORTUNITY_COST` will be recomputed from confirmed strict-decimal inputs.
4. **Downstream Decisions Affected:**
   - `SellScore` (`DEC-A01`, `DEC-B01`, `DEC-B02`): cannot be implemented until `DEC-B01`, `DEC-B02`, and `alpha_i`-band numeric recalibration also clear.
   - `DEC-H01` (`Confidence`): benefits from annualized decimal `expected_return` and `volatility` / `max_drawdown` scale alignment.
   - Spec Section 19 Rebalancing Trigger: `rebalance_threshold` in `[0, 1]` aligns directly with `W_i` and `TargetWeight_i` (`[0, 1]`).

### 3.5 Test Implications

- **No Test Files Modified Here:** Per documentation-only scope, existing Phase 1 permissive tests remain untouched in `tests/liquidation/`.
- **Existing Phase 1 Tests Scheduled for Future Update When Implementation PR Runs:**
  - [`tests/liquidation/test_schemas.py`](../../tests/liquidation/test_schemas.py): `test_unbounded_liquidity_and_unconfirmed_conventions_not_over_locked` (lines 141–149) and `test_rebalance_threshold_accepts_unconfirmed_percentage_point_units` (lines 371–374).
  - [`tests/liquidation/test_calculations.py`](../../tests/liquidation/test_calculations.py): `test_calculate_tax_does_not_auto_convert_or_cap_unconfirmed_units` (lines 47–48) and `test_calculate_risk_preserves_formula_when_max_drawdown_negative` (lines 79–81).
  - [`tests/liquidation/test_factors.py`](../../tests/liquidation/test_factors.py): `test_no_unit_conversion_or_sign_applied_to_raw_values` (lines 132–137).
- **Test Plan Scenarios to Add in Future Implementation ([`phase-2-test-plan.md`](phase-2-test-plan.md)):**
  - Add `DEC-J01` verification scenarios covering:
    1. Rejection of negative `max_drawdown` and values `> 1.0` at the engine boundary (with ETL converting negative upstream feeds beforehand) and `RISK_norm` recomputation,
    2. Rejection of percentage-point `tax_rate` values (`> 1.0`) at the engine boundary,
    3. Rejection of percentage-point `rebalance_threshold` values (`> 1.0`) and parity with `[0, 1]` portfolio weights,
    4. `expected_return` and `volatility` annualized-decimal horizon consistency across all asset types, and
    5. `PolicyRegistry.require(DecisionId.DEC_J01)` enforcement where gated.

### 3.6 Validation & Data Requirements

With the Project Owner decision recorded on `2026-12-01` for `DEC-J01`, the remaining operational/data checks before implementation are:

1. **Data Engineering ETL Audit & Horizon Documentation:** Verify across all 7 `AssetType`s (`stock`, `MF`, `gold`, `FD`, `bond`, `real_estate`, `cash`) that:
   - Negative `max_drawdown` feeds are converted to non-negative `[0, 1]` magnitudes in ETL before reaching the engine,
   - `tax_rate` and `rebalance_threshold` arrive as `[0, 1]` decimals (percentage-point inputs are not passed to the engine), and
   - `expected_return` (`mu_i`) and `volatility` (`sigma_i`) are emitted as annualized decimals on the exact same documented horizon across all asset types (plus documenting `L_i` scale, whose PDF Section 3 bounds after `∈` were blank).
2. **Engine-Boundary Rejection Verification:** Ensure no silent `/ 100` heuristic conversion is ever introduced at the engine boundary.

### 3.7 Remaining Unresolved Items & Historical Ambiguities (DEC-J01)

1. **Retained Historical Ambiguities Addressed by Owner Choice (2026-12-01):**
   - `max_drawdown`: Non-negative `[0, 1]` at the engine boundary; Data Engineering ETL converts negative upstream feeds (`RQ-J01-2`).
   - `tax_rate` & `rebalance_threshold`: Strict `[0, 1]` decimals at the engine boundary; percentage-point inputs are rejected.
   - `expected_return` & `volatility`: Annualized decimals on the same documented horizon across asset types (`RQ-J01-1` and `Risk` scale parity).
2. **Adjacent Input Scale (`liquidity` `L_i`, PDF Section 3):** PDF Section 3 leaves `L_i ∈ ` blank (`schemas.py` leaves `liquidity` unbounded); Data Engineering feed documentation should still record `L_i`'s scale alongside `DEC-J01` fields.
3. **Governance / Co-Signature Status:** Register matrix originally listed `Data Engineering` and status line listed `Data Engineering & Finance` (`phase-2-stakeholder-decision-review.md` lines 639, 702). This document records **Project Owner approval on 2026-12-01 only** and does not claim Data Engineering, Finance, or Quantitative Research co-signature.

### 3.8 Decision Attribution & Governance Record (DEC-J01)

| Role / Authority | Source / Scope | Status as of 2026-12-01 |
|---|---|---|
| **Project Owner** | Direct owner policy selection recorded in this analysis (`2026-12-01`) | **APPROVED (2026-12-01):** Strict engine-boundary decimals — `max_drawdown` `[0, 1]` non-negative (negative upstream feeds converted by Data Engineering ETL); `tax_rate` and `rebalance_threshold` `[0, 1]` (percentage-point inputs rejected at engine boundary); `expected_return` and `volatility` annualized decimals on the same documented horizon across asset types. |
| **Data Engineering Lead** | Register Decision Status Summary Matrix (`Primary Stakeholder`, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 313) & Status Line | **Not recorded here** (no Data Engineering co-signature claimed in this PR). |
| **Finance Lead / Authorized Finance Signatory** | Register Per-Decision Approval Status ([`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 295) | **Not recorded here** (no Finance co-signature claimed in this PR). |
| **Quantitative Research** | `Risk = 0.5 * sigma + 0.5 * DD` & `DEC-H01` dependency | **Not recorded here** (no Quant co-signature claimed in this PR). |
| **Repository Code Owners (`@aaryaakhandwani`, `@swayamtalreja`)** | [`.github/CODEOWNERS`](../../.github/CODEOWNERS) | PR review/merge approval required for merging repository updates. |

---

## 4. Cross-Decision Dependency Summary (`DEC-A01` & `DEC-J01`)

| Pipeline Stage | Governing Decision(s) | Current Code State (`origin/main`) | Status & Remaining Blockers |
|---|---|---|---|
| **1. Request & Asset Validation** | **`DEC-J01`** *(Owner Approved 2026-12-01)* | Permissive in [`schemas.py`](../../src/liquidation/schemas.py) (`max_drawdown` signed/unbounded; `tax_rate >= 0`; `rebalance_threshold >= 0`) | Policy recorded; schema enforcement deferred until scoring blockers (`DEC-B01`, `DEC-B02`, `alpha_i` recalibration) clear |
| **2. Derived Variables & Normalization** | **`DEC-J01`** *(Owner Approved 2026-12-01)* | Pure formulas in [`calculations.py`](../../src/liquidation/calculations.py) and `prepare_factors` in [`factors.py`](../../src/liquidation/factors.py) (`RISK`, `TAX`, `OPPORTUNITY_COST` marked provisional) | Policy recorded; ETL conversion & recomputation deferred with implementation |
| **3. Factor Weights & Regime/Urgency** | `DEC-B01`, `DEC-B02` *(PENDING)* | Neutral `FactorWeights` in [`weights.py`](../../src/liquidation/weights.py) (`>= 0`, no defaults) | **BLOCKED:** `DEC-B01` and `DEC-B02` remain **PENDING** |
| **4. Base `SellScore` & Factor Contributions** | **`DEC-A01`** *(Owner Approved 2026-12-01)*, `DEC-B01`, `DEC-B02`, **`DEC-J01`** | Intentionally not implemented (`PolicyRegistry.require` raises `PolicyNotConfiguredError`) | **BLOCKED:** `DEC-A01` signs & `DEC-J01` units recorded, but **`DEC-B01`**, **`DEC-B02`**, and **`alpha_i`-band recalibration** remain **PENDING** |
| **5. Intelligence Overlay & Rebalance Trigger** | `DEC-C01`, `DEC-D01` *(PENDING)*, **`DEC-J01`** (`rebalance_threshold`) | `clip_symmetric` helper only in [`scoring_utils.py`](../../src/liquidation/scoring_utils.py) | `DEC-C01`, `DEC-D01`, and `alpha_i`-band calibration remain **PENDING** |
| **6. Override, Confidence & Explanation** | **`DEC-A01`**, `DEC-E01`, `DEC-H01`, `DEC-I01`, **`DEC-J01`** | `check_contribution_reconciliation` helper only in [`scoring_utils.py`](../../src/liquidation/scoring_utils.py) | `DEC-E01`, `DEC-H01`, `DEC-I01`, and Section 21A negative-contribution phrasing remain **PENDING** |

---

## 5. Decision Record & Remaining Blockers Before Implementation

> [!IMPORTANT]
> **Scoped Implementation Hold:** Although the Project Owner recorded policy approvals for `DEC-A01` and `DEC-J01` on `2026-12-01`, **no scoring code, schema tightening, or test modification is implemented in this PR** because **`DEC-B01`**, **`DEC-B02`**, and **Section 14 `alpha_i`-band numeric recalibration** remain unresolved blockers.

### Recorded Decision Log (`DEC-A01` & `DEC-J01`)

- **DEC-A01 Status:** **Project Owner Approved (2026-12-01)** — Interpretation A; higher `SellScore` means sell first; factor signs: `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`.
  - *Approver & Date:* Project Owner (`2026-12-01`).
  - *Co-Signatures:* None recorded in this PR (no Finance or Quantitative Research co-signature is claimed).
  - *Open Follow-Up:* **Section 14 `alpha_i`-band numeric recalibration remains PENDING** (and Section 21A negative-contribution explanation wording remains to be finalized).
- **DEC-J01 Status:** **Project Owner Approved (2026-12-01)** — Strict engine-boundary decimals: `max_drawdown` non-negative magnitude `[0, 1]` with upstream negative feeds converted by Data Engineering ETL; `tax_rate` and `rebalance_threshold` in `[0, 1]` with percentage-point values rejected at the engine boundary; `expected_return` and `volatility` annualized decimals on the same documented horizon across all asset types.
  - *Approver & Date:* Project Owner (`2026-12-01`).
  - *Co-Signatures:* None recorded in this PR (no Data Engineering, Finance, or Quantitative Research co-signature is claimed).

### Remaining Decisions & Blockers Still Required Before Scoring Code Implementation

1. **`DEC-B01` (PENDING):** Market regime weight normalization (`RISK_OFF` weight sum `1.15` vs `1.00`).
2. **`DEC-B02` (PENDING):** Urgency weight adjustment interaction with `RISK_OFF` (`w_E = 0.00` floor / residual `OC` return sensitivity).
3. **Section 14 `alpha_i`-Band Numeric Recalibration (PENDING):** Confirm recalibrated `alpha_i` thresholds given Interpretation A's `[-0.40, +0.60]` `BaseSellScore` range under Section 7 base weights.
4. **Remaining Phase 2 Decisions (`DEC-C01` through `DEC-I01`, PENDING):** Intelligence overlay interaction, real estate policy, single-asset override, safety caps/shortfall, churn ordering, confidence metric, and output contract.
5. **Governance Transcription & Optional Functional Co-Sign-Off:** Transcribe recorded decisions into [`phase-2-business-decisions.md`](phase-2-business-decisions.md) / [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) in a follow-up update if required by `@aaryaakhandwani` / `@swayamtalreja` ([`.github/CODEOWNERS`](../../.github/CODEOWNERS)), and obtain any organizationally required Finance / Quant / Data Engineering co-signatures prior to production rollout.
