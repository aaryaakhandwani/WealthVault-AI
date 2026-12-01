# Smart Liquidation Engine — Phase 2 Policy Decision Analysis: DEC-A01 & DEC-J01

> [!CAUTION]
> **NO POLICY IS APPROVED. BOTH `DEC-A01` AND `DEC-J01` ARE `PENDING`.**
> This document is policy-decision preparation and analysis only. Neither `DEC-A01` nor `DEC-J01` (nor any of the other nine Phase 2 decisions `DEC-B01` through `DEC-I01`) is approved, altered, defaulted, or implemented here. All 11 decisions remain **PENDING** formal human stakeholder sign-off. Any recommended option or technical proposal described below is strictly a **proposal for stakeholder review** (user, Finance, Quantitative Research, and Data Engineering) — not a selected or approved policy. No mathematical formula, sign convention, unit conversion, or default policy value may be hardcoded in production code prior to explicit written approval and register update.

---

## Document Metadata & Source Baseline

- **Target Decisions:** `DEC-A01` (SellScore directionality and factor contribution signs) and `DEC-J01` (Input convention standardization: drawdown, tax rate, horizon)
- **Decision Status:** **`DEC-A01`: `PENDING`** | **`DEC-J01`: `PENDING`** | **`DEC-B01`–`DEC-I01`: `PENDING`** (All 11 Phase 2 decisions await explicit human sign-off; no policy is approved.)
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
| **Grounded Option (Proposed, Not Approved)** | An option, interpretation, or recommendation explicitly stated in `phase-2-business-decisions.md` or `phase-2-stakeholder-decision-review.md` for stakeholder review. None is approved. |
| **Decision Framing (Proposal / Not Approved)** | Reviewer-structured framing or candidate recommendation across sub-choices implied by unresolved questions in the register or PDF, provided strictly for human review. |
| **Analysis / Reviewer Observation** | Mathematical derivation, dependency trace, or inconsistency identified by inspecting the specification and code together. |
| **Open Question / Unresolved Ambiguity** | A gap, contradiction, or missing operational parameter that requires human stakeholder resolution. |

---

## 1. Executive Summary: Why DEC-A01 and DEC-J01 Gate Phase 2 Scoring

`DEC-J01` and `DEC-A01` sit at the two boundaries of the policy-independent Phase 2 factor pipeline implemented in [`src/liquidation/factors.py`](../../src/liquidation/factors.py):

1. **Upstream Input Boundary (`DEC-J01` — `PENDING`):** [`compute_derived_metrics`](../../src/liquidation/calculations.py) and [`prepare_factors`](../../src/liquidation/factors.py) pass Phase 1 inputs straight through without unit conversions or drawdown sign adjustments. As documented in [`phase-2-foundations.md`](phase-2-foundations.md), the raw and normalized `RISK`, `TAX`, and `OPPORTUNITY_COST` columns in `FactorTable` are **provisional** and cannot be treated as valid scoring inputs until `DEC-J01` fixes `max_drawdown` sign/scale, `tax_rate` units, `rebalance_threshold` units, and `expected_return` / `volatility` horizon conventions.
2. **Downstream Scoring Boundary (`DEC-A01` — `PENDING`):** Once `FactorTable` produces normalized `[0.0, 1.0]` columns and `FactorWeights` supplies non-negative weights, computing `BaseSellScore_i` requires a signed linear combination. Spec Sections 11 and 21A conflict with Spec Section 15.1 (`Tax_i_norm (asc)` tie-breaker) and Section 23 (`CORE PRINCIPLE`) on whether higher `Tax` and `Opportunity Cost` encourage or discourage selling.

Per [`phase-2-foundations.md`](phase-2-foundations.md) ("Smallest next step"), resolving `DEC-A01` and `DEC-J01` is necessary for the `SellScore` component, but **not sufficient on its own**: `DEC-B01` (regime weight normalization) and `DEC-B02` (urgency weight adjustment and `w_E = 0` interaction with `OC`) — plus reconciling Section 14 `alpha_i` thresholds if `DEC-A01` Interpretation A is chosen — are also required before `SellScore` can be implemented. Accordingly, **no scoring code, schema tightening, or policy default is implemented in this PR**.

---

## 2. DEC-A01: SellScore Directionality and Factor Contribution Signs

### 2.1 Source-Backed Facts

- **Approval Status:** **`PENDING`**. Listed as unresolved in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 20, 64), [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 7, 119, 744), and [`phase-2-foundations.md`](phase-2-foundations.md) (lines 33, 37).
- **Blocker Status:** Matrix classification in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (line 303) is **`YES — Direct Blocker for Scoring`**. [`phase-2-foundations.md`](phase-2-foundations.md) (lines 37, 58) states it blocks the `SellScore` formula and factor contributions.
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
  - [`tests/liquidation/test_policy.py`](../../tests/liquidation/test_policy.py) (`TestNoDefaultsGuards`) guards against exposing any attribute containing `DEFAULT`, `REGIME_WEIGHTS`, `SIGN`, or `THRESHOLD` on `src.liquidation`.
  - [`docs/smart-liquidation/phase-2-test-plan.md`](phase-2-test-plan.md): `test_sell_score_calculation_invariants` (line 43) is tagged **`Requires Approval (DEC-A01 signs)`**; `test_factor_contributions_sum_integrity` (line 52) and `test_explain_contribution_reconciliation` (line 92) require contribution sums to reconcile within `1e-9`.

### 2.2 Grounded Stakeholder Options & Decision Framing (All Proposed, None Approved)

#### Grounded Options Stated in Existing Documentation

From [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 53–58) and [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 127–134) — **all proposed, none approved**:

1. **Interpretation A — Tax & Opportunity Cost Penalize Selling (labeled "Economically Rational" in register; candidate recommendation for review, not approved):**
   $$\text{SellScore}_i = + w_L L_{\text{norm}} + w_R \text{Risk}_{\text{norm}} + w_P LP_{\text{norm}} - w_T \text{Tax}_{\text{norm}} - w_{OC} OC_{\text{norm}} - w_E \text{AdjReturn}_{\text{norm}}$$
   - Higher `SellScore` means more attractive to sell / sell first; factor signs are `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`.
   - High realized-gain tax and high expected opportunity cost reduce `SellScore_i`, protecting those assets from liquidation.
2. **Interpretation B — Section 11 Literal (proposed, not approved):**
   $$\text{SellScore}_i = + w_L L_{\text{norm}} + w_R \text{Risk}_{\text{norm}} + w_T \text{Tax}_{\text{norm}} + w_P LP_{\text{norm}} + w_{OC} OC_{\text{norm}} - w_E \text{AdjReturn}_{\text{norm}}$$
   - Matches Section 11 (as transcribed in the register) and Section 21A literally: higher `Tax_norm` and higher `OC_norm` increase `SellScore_i`, prioritizing high-tax and high-`mu * V` assets for sale.
3. **Interpretation C — Inverted `SellScore` Minimization (proposed, not approved):**
   - `SellScore` is defined as retention desirability (higher = keep), so the engine minimizes `SellScore` when liquidating rather than maximizing it.

#### Decision Framing & Compatibility Reconciliation (Proposals / Questions for Stakeholder Review)

To ensure a sign-off produces an unambiguous engineering contract, stakeholders (User, Finance, and Head of Quantitative Research) should explicitly review and decide the following points (**none is pre-approved**):

- **Framing A1 — Sign Vector Across All Six Factors:** While the register's clarification question focuses on `Tax_i_norm` and `OC_i_norm`, `BaseSellScore` requires an explicit sign $s_k \in \{+1, -1\}$ for all six `FactorName` terms (`LIQUIDITY`, `RISK`, `TAX`, `LOSS_PROBABILITY`, `OPPORTUNITY_COST`, and `ADJUSTED_RETURN`), matching `RQ-A01-1` in [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md). Under the candidate **Interpretation A proposal**, the full 6-factor sign vector is `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`, with higher `SellScore` meaning sell first.
- **Framing A2 — Tax-Loss Harvesting Compatibility Check (Analysis):** The register question asks whether the desk intends a positive `Tax` sign *"for tax-loss harvesting / another objective"*. However, under Spec Section 5 / [`calculations.py`](../../src/liquidation/calculations.py) (`Tax_i = max(0, G_i) * T_i`), all assets with unrealized losses ($G_i \le 0$) receive `Tax_i = 0.0`, which maps to `Tax_i_norm = 0.0` whenever any asset in $S$ has positive tax.
  - Under Interpretation B (`+ w_T * Tax_norm`), loss-making assets receive the *minimum* tax contribution (`0.0`), while assets with the *largest positive capital-gains tax* receive the *maximum* sell boost (`+w_T`) — the opposite of tax-loss harvesting.
  - Under Interpretation A (`- w_T * Tax_norm`), loss-making assets receive `-0.0` (unpenalized) while high-tax gain assets are penalized by `-w_T`.
  - If the desk wants active tax-loss *bonus* differentiation among loss-making assets (e.g., negative `Tax_i` for tax credits), Spec Section 5's `max(0, G_i)` rule itself would require a separate policy change, not just a sign flip in `DEC-A01`.
- **Framing A3 — Reconciling Incompatible Spec Statements (Section 11/21A vs. Section 15.1 & Section 23, Analysis):**
  - PDF Section 15.1 (p. 5) breaks ties by `Tax_i_norm (asc)` (preferring lower tax when `AdjSellScore` and `L_i_norm` tie), which aligns with Interpretation A (`- w_T * Tax_norm`) and conflicts with Section 11/21A's literal `+ w_T * Tax_i_norm`.
  - PDF Section 23 (`CORE PRINCIPLE`, p. 9) writes `Decision = Future Potential (AdjReturn) - Risk - Liquidity cost - Tax impact ...` (a retention/hold-value perspective: `+AdjReturn`, `-Risk`, `-Liquidity cost`), whereas Section 11 is sell-oriented (`Higher SellScore_i -> more attractive to sell`, `+Liquidity`, `+Risk`, `-AdjReturn`).
  - **Proposed Reconciliation for Review:** Adopt Interpretation A (`Higher SellScore -> sell first`, `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`), treating Section 11/21A's `+Tax` and `+OC` as sign errors relative to Section 15.1 and Section 23's cost-penalty principle. Alternatively, if Finance/Quant intentionally want Section 11 literal (`Interpretation B`), Section 15.1's tie-breaker and Section 23's wording would need to be amended or explicitly overridden.

### 2.3 Consequences

| Dimension | Interpretation A (`-Tax`, `-OC`) *(Proposed, Not Approved)* | Interpretation B (`+Tax`, `+OC`, Sec 11/21A literal) *(Proposed, Not Approved)* | Interpretation C (Minimize `SellScore`) *(Proposed, Not Approved)* |
|---|---|---|---|
| **Tax Efficiency & Fiduciary Behavior** | **Source-backed (register):** Protects high-gain/high-tax assets; aligns with wealth management fiduciary standards and Section 15.1 `Tax_i_norm (asc)` tie-breaker *(analysis)*. | **Source-backed (register):** Severe tax inefficiency — liquidates highest-tax-liability assets before zero-tax assets, triggering unnecessary capital gains tax. | Depends on full sign convention of retention score; if signs match Sec 23 (`+AdjReturn, -Risk, -Liquidity cost, -Tax`), aligns with retention value. |
| **Opportunity Cost (`OC = mu * V`) Behavior** | *(Analysis)* Protects large positions with high positive expected return (`mu * V`), while depreciating positions (`mu < 0`) receive `OC_norm = 0.0` (least protected). | *(Analysis)* Penalizes holding large, high-return positions by pushing them to the top of the sell queue. | Must be inverted consistently with all other factors. |
| **Score Range & Section 14 `alpha_i` Band Reachability** | *(Analysis — pure arithmetic)* Under Sec 7 base weights (`NEUTRAL`, `TU > 7`), positive weights sum to `w_L + w_R + w_P = 0.60` and negative weights sum to `w_T + w_OC + w_E = 0.40`. Thus `BaseSellScore_i` lies strictly in **`[-0.40, +0.60]`**. Even with max `+0.15` intelligence overlay (`DEC-C01`), `AdjSellScore_i <= +0.75`. Under `RISK_OFF` normalized weights (`DEC-B01` Interpretation A: `w_L + w_R + w_P ≈ 0.6957`), `BaseSellScore_i <= +0.6957`. Hence the Section 14 `>= 0.70` (`alpha_i = 0.70`) band is **unreachable** from `BaseSellScore` alone in `NEUTRAL` (and in `RISK_OFF` without intelligence overlay), requiring explicit **`alpha_i`-band numeric recalibration** or confirmation. | *(Analysis — pure arithmetic)* Under Sec 7 base weights, positive weights sum to `0.90` and negative weight is `0.10`, so `BaseSellScore_i` lies in **`[-0.10, +0.90]`**, making the `[0.40, 0.70)` and `>= 0.70` bands in Section 14 readily reachable. | **Source-backed (register):** Requires inverting all Section 15.1 sort orders, plus *(analysis)* Section 14 `alpha_i` thresholds, Section 12 overlay signs, and Section 17 override comparisons. |
| **Spec Consistency** | Contradicts literal text of Section 11 (as transcribed) and Section 21A (`+Tax`, `+OC`); aligns with Section 15.1 tie-breaker *(analysis)* and Section 23 cost-penalty concept. | Matches Section 11/21A; contradicts Section 23 (`- Tax impact`) and Section 15.1 `Tax_i_norm (asc)` *(analysis)*. | Contradicts Section 11's `"Higher SellScore_i -> more attractive to sell"`. |
| **Explanation Engine (Sec 21A)** | *(Analysis)* Negative contributions (`-w_T * Tax_norm`, `-w_OC * OC_norm`, `-w_E * AdjReturn_norm`) must be phrased without contradicting a sell action (e.g., citing `"Lower tax impact vs alternatives"` when `Tax_norm` is small, or filtering out offsetting retention penalties). | Literal Section 21A formulas apply, but explaining `"Sell because higher tax"` would directly contradict typical client expectations. | Requires rewriting Section 21A attribution direction. |

### 2.4 Implementation Dependencies

1. **`PolicyRegistry` Gate ([`src/liquidation/policy.py`](../../src/liquidation/policy.py)):** Any Phase 2 `SellScore` calculator must call `PolicyRegistry.require(DecisionId.DEC_A01)` and fail with `PolicyNotConfiguredError` if absent.
2. **`FactorWeights` Validation ([`src/liquidation/weights.py`](../../src/liquidation/weights.py)):** Currently enforces non-negative weights (`>= 0.0`). If `DEC-A01` is approved using a separate sign map $s_k \in \{+1, -1\}$ (as in the proposed `SellScoreFormulaStrategy` / Interpretation A), `FactorWeights` remains valid as-is. If `DEC-A01` instead encodes signs directly into weight values, `FactorWeights` non-negative validation must be explicitly redesigned (`phase-2-foundations.md` line 17).
3. **Prerequisite Co-Blockers for `SellScore` (`phase-2-foundations.md` line 58):** `DEC-A01`, `DEC-B01` (regime weight normalization), `DEC-B02` (urgency adjustment / `w_E = 0` behavior), and `DEC-J01` (input units/sign/horizon) must all be resolved before building the `SellScore` component.
4. **Downstream Dependent Decisions:**
   - **`DEC-B02` (per register):** Residual return sensitivity through `OC` depends on the sign of `OC` decided in `DEC-A01`.
   - **`DEC-E01` (reviewer-observed in review pack):** Proposed `SingleScore` and `MultiScore` use identical factor terms and directionality as `AdjSellScore`, and Section 17's `argmin` vs `argmax` depends on whether higher `SellScore` means "sell first" (Options A/B) or "retain" (Option C).
   - **`DEC-C01` / `DEC-D01` (analysis):** Context overlay terms (`+0.05 * L_norm`, `+0.05 * LP_norm`, `+0.05 * Risk_norm`, real estate `±0.05 * (1 - L_norm)`) assume higher `AdjSellScore` means higher sell attractiveness; Option C would invert them.
   - **`DEC-F01` / Section 14 `alpha_i` Calibration (analysis):** If Interpretation A is approved and shifts `BaseSellScore_i` into `[-0.40, +0.60]` under base weights, Section 14's `alpha_i` thresholds (`0.70`, `0.40`) require explicit **numeric recalibration** or confirmation before allocation/scoring code can be finalized.

### 2.5 Test Implications & Acceptance Criteria

- **No Test Files Modified Here:** While `DEC-A01` remains `PENDING`, no tests in `tests/liquidation/` are modified or parameterized for an unapproved policy.
- **Gated Scenario in [`phase-2-test-plan.md`](phase-2-test-plan.md):** `test_sell_score_calculation_invariants` (line 43) is tagged `Requires Approval (DEC-A01 signs)` and must remain excluded from mandatory acceptance until `DEC-A01` (and co-blockers `DEC-B01`, `DEC-B02`, `DEC-J01`) are signed off.
- **Confirmed Invariants That Must Hold Regardless of Sign Choice:**
  - `test_factor_contributions_sum_integrity`: $\sum_k C_{i,k}$ must equal `BaseSellScore_i` within `1e-9` (using [`check_contribution_reconciliation`](../../src/liquidation/scoring_utils.py)).
  - `test_explain_contribution_reconciliation`: `TotalSellScore_i == sum(BaseContributions) + Delta_intelligence` within `1e-9`.
  - `test_explain_no_fabricated_factors` and `test_explanation_top_contributors_filter`: rank by $|\text{contribution}|$ and ignore $|\text{contribution}| < 0.02$ without contradictory wording.
- **Guard Tests in [`tests/liquidation/test_policy.py`](../../tests/liquidation/test_policy.py):** `TestNoDefaultsGuards` enforces that `src.liquidation` exposes no `DEFAULT`, `REGIME_WEIGHTS`, `SIGN`, or `THRESHOLD` policy constants while decisions remain pending.
- **Acceptance Criteria Once Approved (Future Implementation Gate):** Parameterized unit tests verifying the approved 6-factor sign polarity, reconciliation with Section 15.1 tie-breaking, and `AdjSellScore` distribution against confirmed/recalibrated Section 14 `alpha_i` bands.

### 2.6 Validation & Data Requirements

Before and during stakeholder sign-off on `DEC-A01`, the following validation/data evidence should be reviewed:

1. **Explicit 6-Factor Sign Specification:** Written confirmation of $s_k \in \{+1, -1\}$ for all six `FactorName` members (`LIQUIDITY`, `RISK`, `TAX`, `LOSS_PROBABILITY`, `OPPORTUNITY_COST`, `ADJUSTED_RETURN`) and confirmation that higher `SellScore` means sell first (or explicit rejection in favor of Option C).
2. **Portfolio Simulation / Backtest Evidence (Data Requirement):** Quantitative comparison of Interpretations A vs B across representative client portfolios (including assets with unrealized gains, unrealized losses where `Tax = 0`, negative `mu`, and varying position sizes `V_i`), measuring:
   - Total realized capital gains tax (`sum(Tax_sold)`),
   - Opportunity cost foregone, and
   - Distribution of `BaseSellScore_i` and `AdjSellScore_i` relative to Section 14 `alpha_i` bands (`0.40`, `0.70`) — including proposed `alpha_i`-band numeric recalibration if Interpretation A is chosen — and Section 17 `delta = 0.05`.
3. **Explanation Engine Sign-Off Rule:** Written confirmation of how negative factor contributions (`-w_T * Tax_norm`, `-w_OC * OC_norm`, `-w_E * AdjReturn_norm`) should be surfaced or suppressed in Section 21A `Reason_i` text so explanations never contradict a sell recommendation.

### 2.7 Unresolved Ambiguities

1. **Full 6-Factor Scope (`RQ-A01-1` from review pack):** The register question asks only about `Tax_i_norm` and `OC_i_norm`. Formal sign-off should confirm all six signs (`LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-` under proposed Interpretation A).
2. **Tax-Loss Harvesting Objective (`RQ-A01-2` from review pack + Section 5 analysis):** If a positive `Tax` sign is intended for tax-loss harvesting, no specification defines how `Tax_i = max(0, G_i) * T_i` (which treats all losses identically as `0.0`) would represent loss-harvesting priority.
3. **Section 15.1 Tie-Breaker Contradiction (PDF-verified):** PDF Section 15.1 sorts ties by `Tax_i_norm (asc)` (lower tax preferred to sell), directly contradicting Section 11/21A's positive `+ w_T * Tax_i_norm` term.
4. **Section 11 PDF Formatting Omission (PDF-verified):** PDF p. 3 omits explicit `+` operators before `(w_R ...)`, `(w_T ...)`, `(w_P ...)`, `(w_OC ...)`; only Section 21A confirms the literal `+` signs in the PDF's authorial intent.
5. **Section 23 Polarity Mismatch:** Section 23 writes `Decision = Future Potential (AdjReturn) - Risk - Liquidity cost - Tax impact ...`, which is retention-oriented (`+AdjReturn`, `-Risk`, `-Liquidity cost`), whereas Section 11 is sell-oriented (`+Liquidity`, `+Risk`, `-AdjReturn`).
6. **Section 14 `alpha_i`-Band Numeric Recalibration Under Interpretation A (Analysis — PENDING):** Under Interpretation A, `BaseSellScore_i` in `NEUTRAL` is capped at `+0.60` (and `+0.6957` in `RISK_OFF` normalized), leaving Section 14's `>= 0.70` band unreachable from `BaseSellScore` alone unless thresholds are recalibrated or explicitly confirmed.
7. **Owner Discrepancy:** Register matrix names `Head of Quantitative Research`; per-decision status line names `Finance` (`phase-2-stakeholder-decision-review.md` lines 98–100).

### 2.8 Exact Owner Sign-Offs Required (DEC-A01)

Because the existing repository documents list two different stakeholder owners without reconciling them, both must be addressed explicitly — and **neither sign-off has been recorded yet**:

| Role / Authority | Source | Current Status & Required Action |
|---|---|---|
| **Head of Quantitative Research** | Register Decision Status Summary Matrix (`Primary Stakeholder`, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 303) | **`PENDING`** — Technical/quantitative sign-off required on factor signs $s_k$, `OC` sign interaction with `DEC-B02`, Section 14 `alpha_i`-band calibration, and `DEC-E01` alignment. |
| **Finance Lead / Authorized Finance Signatory** | Register Per-Decision Approval Status (`PENDING FINANCE SIGN-OFF`, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 64) | **`PENDING`** — Binding fiduciary/tax policy sign-off required on `Tax` and `OC` directionality (Interpretation A vs B vs C). |
| **Repository Code Owners (`@aaryaakhandwani`, `@swayamtalreja`, `@onkardamal`)** | [`.github/CODEOWNERS`](../../.github/CODEOWNERS) | PR review/merge approval required when transcribing signed-off decisions into the register and subsequent Phase 2 implementation PRs. |

---

## 3. DEC-J01: Input Convention Standardization (Drawdown, Tax Rate, Horizon)

### 3.1 Source-Backed Facts

- **Approval Status:** **`PENDING`**. Listed as unresolved in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 20, 295), [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 7, 639, 754), and [`phase-2-foundations.md`](phase-2-foundations.md) (lines 33, 47).
- **Blocker Status:** Matrix classification in [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (line 313) is **`YES — Blocker for Engine Inputs`**.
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

### 3.2 Grounded Proposal & Decision Framing (All Proposed, None Approved)

#### Grounded Proposal Stated in Existing Documentation

From [`phase-2-business-decisions.md`](phase-2-business-decisions.md) (lines 288–294) and [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) (lines 656–658), the register lists a single candidate proposal (**proposed, not approved**):

- **Proposed Standardization (Strict Decimal Units at All Internal Calculation Boundaries — candidate proposal for review):**
  - `max_drawdown`: Non-negative magnitude in `[0, 1]` (or decimal scale).
  - `tax_rate`: Decimal fraction in `[0, 1]` (e.g., `0.15` for 15%).
  - `rebalance_threshold`: Decimal fraction in `[0, 1]` (e.g., `0.05` for 5%).
  - `expected_return`: Annualized decimal fraction.

#### Decision Framing & Candidate Package for Review (Not an Approved Policy)

Because the register presents four distinct sub-questions (`max_drawdown` sign/scale, `tax_rate` unit, `rebalance_threshold` unit, and `expected_return` horizon) while its clarification question explicitly asks only about the first three as non-negative decimals, stakeholders (User, Data Engineering, Finance, and Quantitative Research) should explicitly decide each sub-dimension (**none is approved**):

1. **Framing J1 — `max_drawdown` (`DD_i`) Sign & Conversion Ownership:**
   - **Proposed Option J1-A (Register + ETL split — candidate recommendation for review):** Engine boundary requires non-negative decimal magnitude in `[0, 1]` (`0.25` for 25% drawdown) and rejects negative values; **Data Engineering ETL** converts any upstream negative drawdown feeds prior to calling the engine.
   - **Alternative Option J1-B (Engine-boundary conversion adapter):** Upstream feeds pass negative drawdowns (`-0.25`) directly into `LiquidationRequest`, and an explicit policy-configured engine adapter converts via `abs(DD)` / `-DD` before `calculate_risk`. *(Note: Silent guessing on mixed-sign portfolios is unsafe because a positive number cannot be distinguished from a missing sign vs. a data error.)*
2. **Framing J2 — `tax_rate` (`T_i`) & `rebalance_threshold` Units & Bounds:**
   - **Proposed Option J2-A (Strict `[0, 1]` decimals at engine boundary — candidate recommendation for review):** Enforce `[0, 1]` at schema validation for both `tax_rate` and `rebalance_threshold`, **rejecting percentage-point values** (`> 1.0`, e.g., `15.0` or `5.0`) at the engine boundary with no silent `/ 100` heuristic. Data Engineering ETL normalizes any percentage-based upstream feeds beforehand.
   - **Alternative Option J2-B (Percentage-point API for `rebalance_threshold` only):** Not proposed by the register; would require explicit `/ 100` conversion inside Section 19 rebalance logic because `W_i` and `TargetWeight_i` are already `[0, 1]`.
3. **Framing J3 — `expected_return` (`mu_i`) Horizon & Volatility (`sigma_i`) Parity:**
   - **Proposed Option J3-A (Annualized decimals on the same documented horizon — candidate recommendation for review):** Both `expected_return` (`mu_i`) and `volatility` (`sigma_i`) are supplied as **annualized decimals on the same documented horizon across all 7 `AssetType`s**, ensuring scale parity in `Risk = 0.5 * sigma_i + 0.5 * DD_i` and `DEC-H01` (`RQ-J01-1`).
   - **Alternative Option J3-B (Horizon-matched to `TU`):** Each asset's `mu_i` is scaled to `TU` days (requires defining day-count convention, compounding vs. simple scaling, and `TU = 0` behavior).

### 3.3 Consequences

1. **Silent Rebalance Trigger Failure (`rebalance_threshold`, Analysis):** In [`schemas.py`](../../src/liquidation/schemas.py), `PortfolioAsset.target_weight` and `RebalanceInfo` target weight maps are strictly `[0.0, 1.0]`, and `W_i = V_i / TotalPortfolio` is in `[0.0, 1.0]`. Consequently, `|W_i - TargetWeight_i|` is bounded in `[0.0, 1.0]`. If a caller passes `rebalance_threshold = 5.0` (interpreting Spec Section 19's `"5–10 percentage points"` literally) without conversion, `|W_i - TargetWeight_i| > 5.0` is **mathematically impossible** and rebalancing would silently never trigger.
2. **`Risk` Sign Inversion & Non-Invertible `RISK_norm` (`max_drawdown`, Source-Backed + Mathematical Proof):**
   - If `DD_i = -0.25` and `sigma_i = 0.20`, `calculate_risk` returns `0.5 * 0.20 + 0.5 * (-0.25) = -0.025`, causing assets with *larger* drawdowns to appear *less* risky.
   - As stated in [`phase-2-foundations.md`](phase-2-foundations.md) line 19, `RISK_norm` **cannot** simply be inverted or rescaled after the fact; it must be recomputed from `0.5 * sigma + 0.5 * DD`. *(Proof by counterexample — analysis):* Take Asset A (`sigma = 0.30`, `DD` magnitude `0.10`) and Asset B (`sigma = 0.10`, `DD` magnitude `0.30`). With positive `DD`, `Risk_A = 0.20` and `Risk_B = 0.20` (tied: both normalize to `0.5`). With negative `DD`, `Risk_A = +0.10` and `Risk_B = -0.10` (different: normalize to `1.0` and `0.0`).
3. **Cross-Asset Distortion in `TAX_norm` and `OPPORTUNITY_COST_norm` (Analysis):** Although uniform scaling across *all* assets in a request cancels out inside `min_max_normalize` for `Tax_norm` and `OC_norm`, any **mixed** feed (e.g., equities in decimals `0.15` alongside bonds/FDs in percentages `15.0`, or equities with annualized `mu` alongside FDs with total-to-maturity `mu`) corrupts relative min-max rankings by orders of magnitude (`100x` or horizon-ratio distortion).
4. **Impact on `DEC-H01` Confidence Score (Analysis):** Spec Section 20 computes `1 - variance(AdjReturn_i, LP_i, Risk_i)` over unnormalized derived quantities. If `expected_return` or `volatility` / `max_drawdown` are in inconsistent horizons or percentage units (`15.0` vs `0.15`), `variance` blows up and clamps `Confidence_i` to `0.0`.
5. **Why Heuristic Auto-Conversion (`/ 100` when `> 1.0`) Is Unsafe (Analysis):** Auto-dividing by `100` whenever a value exceeds `1.0` cannot distinguish `0.5` (meaning `0.5%` in a percentage feed vs `50%` in a decimal feed) or `1.0` (`1%` vs `100%`). Strict unit enforcement at schema/adapter boundaries avoids silent misinterpretation.

### 3.4 Implementation Dependencies

1. **Input Schemas ([`src/liquidation/schemas.py`](../../src/liquidation/schemas.py)):** Updating validation constraints on `PortfolioAsset.max_drawdown`, `PortfolioAsset.tax_rate`, `PortfolioAsset.volatility`, and `RebalanceInfo.rebalance_threshold` depends directly on `DEC-J01`.
2. **Derived Calculations ([`src/liquidation/calculations.py`](../../src/liquidation/calculations.py)):** `calculate_tax`, `calculate_risk`, `calculate_opportunity_cost`, and `calculate_adjusted_return` depend on `DEC-J01` to know whether inputs arrive pre-standardized (with ETL converting negative drawdowns beforehand) or require an explicit policy-configured normalization adapter via `PolicyRegistry.require(DecisionId.DEC_J01)`.
3. **Factor Preparation ([`src/liquidation/factors.py`](../../src/liquidation/factors.py)):** `FactorTable` columns `RISK`, `TAX`, and `OPPORTUNITY_COST` (and downstream `ADJUSTED_RETURN` horizon semantics) are explicitly marked provisional until `DEC-J01` is resolved.
4. **Downstream Decisions Blocked or Affected:**
   - `SellScore` (`DEC-A01`, `DEC-B01`, `DEC-B02`): cannot use `RISK`, `TAX`, `OPPORTUNITY_COST` safely without `DEC-J01`.
   - `DEC-H01` (`Confidence`): depends on `AdjReturn` and `Risk` scales.
   - Spec Section 19 Rebalancing Trigger: depends on `rebalance_threshold` decimal parity with `W_i` and `TargetWeight_i`.

### 3.5 Test Implications & Acceptance Criteria

- **Existing Phase 1 Tests That Must Be Revisited Only After Sign-Off:**
  - [`tests/liquidation/test_schemas.py`](../../tests/liquidation/test_schemas.py): `test_unbounded_liquidity_and_unconfirmed_conventions_not_over_locked` (lines 141–149) and `test_rebalance_threshold_accepts_unconfirmed_percentage_point_units` (lines 371–374).
  - [`tests/liquidation/test_calculations.py`](../../tests/liquidation/test_calculations.py): `test_calculate_tax_does_not_auto_convert_or_cap_unconfirmed_units` (lines 47–48) and `test_calculate_risk_preserves_formula_when_max_drawdown_negative` (lines 79–81).
  - [`tests/liquidation/test_factors.py`](../../tests/liquidation/test_factors.py): `test_no_unit_conversion_or_sign_applied_to_raw_values` (lines 132–137).
  - These tests currently protect the policy-neutral Phase 1 boundary and must **not** be altered until `DEC-J01` is formally approved.
- **Missing Test Plan Scenarios in [`phase-2-test-plan.md`](phase-2-test-plan.md):**
  - Currently **0 scenarios** are tagged `Requires Approval (DEC-J01)`. Once `DEC-J01` is decided, acceptance criteria and new test scenarios should cover:
    1. `max_drawdown` sign/bounds enforcement (e.g., rejecting negative values and values `> 1.0` at the engine boundary if J1-A is approved) and `RISK_norm` recomputation,
    2. `tax_rate` decimal `[0, 1]` bounds (rejecting percentage-point feeds like `15.0` at the engine boundary if strict decimals are approved),
    3. `rebalance_threshold` unit parity with `[0, 1]` portfolio weights (rejecting `5.0` if strict decimals are approved),
    4. `expected_return` and `volatility` annualized-decimal horizon consistency (`OC`, `AdjReturn`, `Risk` parity across asset classes), and
    5. `PolicyRegistry.require(DecisionId.DEC_J01)` enforcement where gated.

### 3.6 Validation & Data Requirements

1. **Upstream Feed Contract Audit (Required from Data Engineering):** Document exact units, sign conventions, missing-data behavior, and calculation horizons for every `AssetType` (`stock`, `MF`, `gold`, `FD`, `bond`, `real_estate`, `cash`) for:
   - `max_drawdown` (`DD_i`),
   - `volatility` (`sigma_i`),
   - `expected_return` (`mu_i`),
   - `tax_rate` (`T_i`),
   - `rebalance_threshold`, and
   - `liquidity` (`L_i`, whose bounds after `∈` are blank in PDF Section 3).
2. **ETL vs. Engine Boundary Contract:** Confirm in writing whether Data Engineering ETL transforms negative drawdowns and percentage feeds into strict `[0, 1]` decimals before calling `LiquidationRequest`, or whether an explicit `DEC-J01` adapter runs inside the engine — and verify **no silent heuristic `/ 100` auto-conversion** is used.
3. **Cross-Asset Horizon Parity Verification:** Verify that `expected_return` (`mu_i`) and `volatility` (`sigma_i`) across equities, mutual funds, gold, FDs, bonds, real estate, and cash are emitted on the exact same documented horizon (e.g., annualized decimal).

### 3.7 Unresolved Ambiguities

1. **`expected_return` Horizon Omitted from Register Question (`RQ-J01-1` from review pack):** The register's four sub-questions include `expected_return` horizon, and its proposal specifies "annualized decimal fraction", yet the register's clarification question omits `expected_return` completely.
2. **Negative Drawdown Conversion Ownership (`RQ-J01-2` from review pack):** The register question presupposes non-negative `max_drawdown`. If upstream feeds emit negative drawdowns (common in market data libraries), formal sign-off must confirm whether Data Engineering ETL or the engine owns conversion.
3. **`volatility` (`sigma_i`) Scale & Horizon Parity (Analysis):** `Risk = 0.5 * sigma_i + 0.5 * DD_i` adds `sigma_i` and `DD_i` directly. Neither the PDF nor the register confirms that `sigma_i` is annualized decimal (rather than daily/monthly or percentage points) or specifies the lookback horizon pairing between `sigma_i` and `DD_i`.
4. **Upper-Bound Edge Cases (`[0, 1]` vs `> 1.0`, Analysis):** Register prose says `max_drawdown` `"in [0, 1] or decimal scale"`. For unlevered long assets `DD <= 1.0`, whereas leveraged or short positions could theoretically exceed `1.0`, and certain tax/penalty regimes could theoretically be questioned for `tax_rate` bounds. Exact upper bounds (`<= 1.0` vs `>= 0.0`) remain unconfirmed.
5. **Rebalance Threshold Domain vs. Spec Section 19 Prose:** Spec Section 19 writes `"5–10 percentage points"` while `W_i` and `TargetWeight_i` are decimals in `[0, 1]`. Whether `rebalance_threshold` API input is `0.05` or `5.0` (rejected vs converted) is unresolved.
6. **Adjacent Input Ambiguity (`liquidity` `L_i`, PDF Section 3):** PDF Section 3 leaves `L_i ∈ ` blank (`schemas.py` leaves `liquidity` unbounded). While not named in `DEC-J01`, Data Engineering feed audits should record `L_i`'s scale alongside `DEC-J01` fields.
7. **Owner Discrepancy:** Register matrix names `Data Engineering`; per-decision status line names `Data Engineering & Finance` (`phase-2-stakeholder-decision-review.md` lines 639, 702).

### 3.8 Exact Owner Sign-Offs Required (DEC-J01)

All required sign-offs below remain **`PENDING`**; none has been recorded:

| Role / Authority | Source | Current Status & Required Action |
|---|---|---|
| **Data Engineering Lead** | Register Decision Status Summary Matrix (`Primary Stakeholder`, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 313) & Status Line | **`PENDING`** — Attest upstream feed units/signs/horizons across all `AssetType`s and confirm ETL vs engine-boundary conversion ownership for `DD_i`, `T_i`, `mu_i`, `sigma_i`, and `rebalance_threshold`. |
| **Finance Lead / Authorized Finance Signatory** | Register Per-Decision Approval Status (`PENDING DATA ENGINEERING & FINANCE SIGN-OFF`, [`phase-2-business-decisions.md`](phase-2-business-decisions.md) line 295) | **`PENDING`** — Confirm financial meaning of `tax_rate` (effective marginal rate in `[0, 1]`), `max_drawdown` magnitude convention, `expected_return` horizon, and `rebalance_threshold` decimal convention. |
| **Quantitative Research (Recommended Co-Reviewer, Analysis)** | Dependency on `Risk = 0.5 * sigma + 0.5 * DD` and `DEC-H01` | **`PENDING`** — Confirm `sigma_i` vs `DD_i` scale/horizon parity and `expected_return` horizon impact on `OC` and `Confidence`. |
| **Repository Code Owners (`@aaryaakhandwani`, `@swayamtalreja`, `@onkardamal`)** | [`.github/CODEOWNERS`](../../.github/CODEOWNERS) | PR review/merge approval required when transcribing signed-off decisions into the register and Phase 2 implementation PRs. |

---

## 4. Cross-Decision Dependency Summary (`DEC-A01` & `DEC-J01`)

| Pipeline Stage | Governing Decision(s) | Current Code State (`origin/main`) | What Remains Blocked (`PENDING`) |
|---|---|---|---|
| **1. Request & Asset Validation** | `DEC-J01` *(PENDING)* | Permissive in [`schemas.py`](../../src/liquidation/schemas.py) (`max_drawdown` signed/unbounded; `tax_rate >= 0`; `rebalance_threshold >= 0`) | Tightening unit/sign bounds or adding explicit ingress conversion policy |
| **2. Derived Variables & Normalization** | `DEC-J01` *(PENDING)* | Pure formulas in [`calculations.py`](../../src/liquidation/calculations.py) and `prepare_factors` in [`factors.py`](../../src/liquidation/factors.py) (`RISK`, `TAX`, `OPPORTUNITY_COST` marked provisional) | Recomputing `FactorTable` from confirmed units/signs/horizons |
| **3. Factor Weights & Regime/Urgency** | `DEC-B01`, `DEC-B02` *(PENDING)* *(plus `DEC-A01` weight-sign constraint)* | Neutral `FactorWeights` in [`weights.py`](../../src/liquidation/weights.py) (`>= 0`, no defaults) | Regime tables, `RISK_OFF` sum normalization, `w_E = 0` / `OC` handling |
| **4. Base `SellScore` & Factor Contributions** | **`DEC-A01`**, `DEC-B01`, `DEC-B02`, **`DEC-J01`** *(all PENDING)* | Intentionally not implemented (`PolicyRegistry.require` raises `PolicyNotConfiguredError`) | Signed factor combination, contribution signs, `alpha_i` range alignment / calibration |
| **5. Intelligence Overlay & Rebalance Trigger** | `DEC-C01`, `DEC-D01`, **`DEC-J01`** (`rebalance_threshold`) *(all PENDING)* | `clip_symmetric` helper only in [`scoring_utils.py`](../../src/liquidation/scoring_utils.py) | Context adjustments and Section 19 rebalance threshold comparison |
| **6. Override, Confidence & Explanation** | **`DEC-A01`**, `DEC-E01`, `DEC-H01`, `DEC-I01`, **`DEC-J01`** *(all PENDING)* | `check_contribution_reconciliation` helper only in [`scoring_utils.py`](../../src/liquidation/scoring_utils.py) | `SingleScore`/`MultiScore` parity, `Reason_i` phrasing, `Confidence` scale parity |

---

## 5. Explicit Human Decisions Still Required (Sign-Off Checklist)

> [!IMPORTANT]
> **No policy is approved in this document.** Both **`DEC-A01`** and **`DEC-J01`** remain **`PENDING`** and await explicit human approval recorded via the approval workflow in [`phase-2-stakeholder-decision-review.md`](phase-2-stakeholder-decision-review.md) before any `PolicyRegistry` implementation, schema tightening, or test parameterization may proceed.

### Proposed Candidate Package Summary (For Review Only — Not Selected or Approved)

- **Proposed `DEC-A01` Candidate (for User / Head of Quantitative Research / Finance review):** Adopt Interpretation A (`Higher SellScore -> sell first`; signs `LIQUIDITY+`, `RISK+`, `TAX-`, `LOSS_PROBABILITY+`, `OPPORTUNITY_COST-`, `ADJUSTED_RETURN-`), subject to explicit Section 14 `alpha_i`-band numeric recalibration and Section 21A negative-contribution explanation wording.
- **Proposed `DEC-J01` Candidate (for User / Data Engineering / Finance / Quant review):** Enforce strict engine-boundary decimals (`max_drawdown` non-negative magnitude `[0, 1]` with upstream negative feeds converted by Data Engineering ETL; `tax_rate` and `rebalance_threshold` in `[0, 1]` with percentage-point values rejected at the engine boundary; `expected_return` and `volatility` as annualized decimals on the same documented horizon across all asset types).

### Required Decisions for `DEC-A01` (Head of Quantitative Research + Finance)

1. **Confirm `SellScore` Directionality:** Confirm whether higher `AdjSellScore` means higher sell attractiveness / sell first (Options A/B) or higher retention desirability (Option C).
2. **Confirm All 6 Factor Signs $s_k \in \{+1, -1\}$:** Explicitly approve the sign for `TAX` and `OPPORTUNITY_COST` (proposed Interpretation A negative cost penalty vs. Option B positive) **and** confirm the signs for `LIQUIDITY`, `RISK`, `LOSS_PROBABILITY`, and `ADJUSTED_RETURN` (`RQ-A01-1`).
3. **Resolve Spec Contradictions:** Confirm whether Section 15.1's `Tax_i_norm (asc)` tie-breaker governs over Section 11/21A's positive `Tax` term, and clarify how Section 23 (`CORE PRINCIPLE`) relates to Section 11.
4. **Confirm Tax-Loss Harvesting Intent (`RQ-A01-2`):** If a positive `Tax` sign is desired for tax-loss harvesting, provide a separate specification revising `Tax_i = max(0, G_i) * T_i` (since Section 5 currently maps all losses to `0.0`).
5. **Confirm Section 14 `alpha_i`-Band Recalibration & Section 21A Explanation Compatibility:** If Interpretation A is chosen (`BaseSellScore <= 0.60` in `NEUTRAL`), decide the recalibrated Section 14 `alpha_i` thresholds (or explicitly confirm `0.40`, `0.70`) and approve how negative contributions are rendered in `Reason_i`.
6. **Reconcile Owner Authority:** Confirm whether `Head of Quantitative Research`, `Finance`, or joint sign-off is binding for `DEC-A01`.

### Required Decisions for `DEC-J01` (Data Engineering + Finance, with Quant Input)

7. **Confirm `max_drawdown` (`DD_i`) Convention, Bounds & ETL Ownership:** Confirm whether `DD_i` at the engine boundary is non-negative magnitude in `[0, 1]` with Data Engineering ETL converting negative upstream feeds (`RQ-J01-2`), or an alternative convention.
8. **Confirm `tax_rate` (`T_i`) Unit & Bounds:** Confirm strict decimal fraction in `[0, 1]` (e.g., `0.15` for 15%), rejecting percentage-point values at the engine boundary with no silent `/ 100` heuristic.
9. **Confirm `rebalance_threshold` Unit & Bounds:** Confirm strict decimal fraction in `[0, 1]` (e.g., `0.05` for 5 percentage points) matching `W_i` and `TargetWeight_i` `[0, 1]` bounds, rejecting percentage-point values at the engine boundary.
10. **Confirm `expected_return` (`mu_i`) Horizon & `volatility` (`sigma_i`) Parity (`RQ-J01-1`):** Explicitly confirm whether both `expected_return` and `volatility` must be annualized decimals on the same documented horizon across all 7 `AssetType`s in `Risk = 0.5 * sigma_i + 0.5 * DD_i`.
11. **Reconcile Owner Authority & Upstream Audit:** Confirm joint `Data Engineering` + `Finance` sign-off authority and provide the upstream feed unit audit across all asset types.

### Blank Stakeholder Record (Do Not Prefill)

- **DEC-A01 Status:** `PENDING` (`[ ] Approve  [ ] Reject  [ ] Defer`) | Approver(s) & Role(s): `________________` | Date: `________` | Evidence Ref: `________________`
- **DEC-J01 Status:** `PENDING` (`[ ] Approve  [ ] Reject  [ ] Defer`) | Approver(s) & Role(s): `________________` | Date: `________` | Evidence Ref: `________________`
