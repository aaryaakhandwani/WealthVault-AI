# Smart Liquidation Engine: Phase 2 Stakeholder Decision Review Pack

**Audience:** Finance and Product stakeholders

**Specification Source (as cited by the register):** `finance/liquidation engine _slight imporve (1).pdf` (v1.0 Refined). This pack was prepared from the repository documents listed below. The PDF itself was not re-read, so every "Section N" reference is as transcribed in the register.

**Status:** All 11 decisions PENDING. Nothing in this document is an approval.

---

## Purpose

This pack helps Finance and Product review and sign off the 11 pending Phase 2 decisions. It does not add policy. Every option, formula, number and owner below is taken from the existing documents, and each item says where it came from. Anything that is a question or a suggestion for the review process, rather than a statement from a source document, is labelled as such.

Review order:

1. [DEC-A01](#dec-a01-sellscore-directionality-and-factor-contribution-signs) (SellScore directionality and factor signs).
2. [DEC-B01](#dec-b01-market-regime-weight-normalization-and-sum-discrepancy) (regime weight normalization).
3. The remaining nine decisions in the [compact register](#priority-2-register-of-the-remaining-nine-decisions).

The foundations document states that DEC-A01 and DEC-B01 are the first two inputs the SellScore formula needs but are **not sufficient on their own**. Urgency-adjusted weights also need DEC-B02, and the RISK, TAX and OPPORTUNITY_COST factor columns are only valid scoring inputs once DEC-J01 fixes the drawdown, tax-rate and horizon conventions (foundations doc, "Smallest next step").

---

## Source documents and link availability

| Document | Where it lives | Link |
|---|---|---|
| Phase 1 foundation | `main` | [phase-1.md](phase-1.md) |
| Phase 2 Business Decision Register ("the register") | PR #5 only | [phase-2-business-decisions.md](phase-2-business-decisions.md) |
| Phase 2 Test Plan ("the test plan") | PR #5 only | [phase-2-test-plan.md](phase-2-test-plan.md) |
| Phase 2 Policy-Independent Foundations ("the foundations doc") | PR #6 only | [phase-2-foundations.md](phase-2-foundations.md) |

**Link availability caveat.** `phase-1.md` exists on `main`, so its link resolves. The three Phase 2 documents are not on `main` yet. The relative links to `phase-2-business-decisions.md`, `phase-2-test-plan.md` and `phase-2-foundations.md` resolve only after PR #5 and PR #6 are merged. Until then, read them on the PR branches:

- PR #5 (register and test plan): [https://github.com/aaryaakhandwani/WealthVault-AI/pull/5](https://github.com/aaryaakhandwani/WealthVault-AI/pull/5)
- PR #6 (foundations, `src/liquidation/policy.py`, `weights.py`, `factors.py`, `scoring_utils.py`): [https://github.com/aaryaakhandwani/WealthVault-AI/pull/6](https://github.com/aaryaakhandwani/WealthVault-AI/pull/6)

**Base commits reviewed**

| Item | Commit |
|---|---|
| `main` | `e74be1fe1706c8fcc34086083f682cb064d7d5d5` (Merge PR #4) |
| PR #5 head (`feature/liquidation-scoring-architecture`) | `7de46de5b48d2f18472866dbe3e700ff4e0320eb` |
| PR #6 head (`feature/phase-2-policy-independent-foundations`) | `f9d1d6c937abc98a49e9469ecfdb6f64ac487a28` |

If either PR changes after these commits, re-check this pack against the new text before using it for sign-off.

---

## How to read this document

Every decision uses the same labelled parts.

| Label | Meaning |
|---|---|
| **Source-backed facts** | Quoted or tightly paraphrased from the register, test plan, foundations doc, or Phase 1 doc/code. Each cites its source and, where useful, the specification section as the register gives it. |
| **Questions for sign-off** | The register's "Recommended Clarification Question" text, labelled proposed. Any further question is labelled **Reviewer-added question, not in source** and is numbered `RQ-<decision>-<n>`. |
| **Options stated in source** | Only the interpretations the register actually lists. All are proposed and none is approved. This pack adds no option and prefers none. |
| **Implementation impact and dependencies** | What the test plan, foundations doc and register say is blocked or linked. A link that is not stated in a source is marked **(reviewer-observed)**. |
| **Evidence or owner input needed** | What the sources say is still needed, plus items marked **(reviewer-added)**. |
| **Stakeholder decision** | A blank block for Finance/Product. The approver writes the selected option or wording. Nothing is prefilled. |

Status vocabulary (from the register legend):

- **Approved invariant:** a rule explicitly confirmed by the specification text, the Phase 1 implementation, or a named stakeholder sign-off.
- **Proposed (not approved):** every "Interpretation", "Architectural Solution", "Recommended", "Proposed" and "Recommend" item in the register. None is an approved rule and none may be hardcoded as a production default.

Names such as `SellScoreFormulaStrategy`, `WeightNormalizationPolicy` and `RealEstateStrategyPolicy` are proposed architecture in the register. The foundations doc states that no concrete policy classes or enums exist in code, because their shapes would embed proposals that have not been approved.

---

## Decision index

- [DEC-A01: SellScore Directionality and Factor Contribution Signs](#dec-a01-sellscore-directionality-and-factor-contribution-signs)
- [DEC-B01: Market Regime Weight Normalization and Sum Discrepancy](#dec-b01-market-regime-weight-normalization-and-sum-discrepancy)
- [Priority 2: register of the remaining nine decisions](#priority-2-register-of-the-remaining-nine-decisions)
  - [DEC-B02: Urgency Weight Adjustment Interaction with Regime Weights](#dec-b02-urgency-weight-adjustment-interaction-with-regime-weights)
  - [DEC-C01: Intelligence Layer Context Adjustments and Thresholds](#dec-c01-intelligence-layer-context-adjustments-and-thresholds)
  - [DEC-D01: Real Estate Liquidation Strategy (Option A vs. Option B)](#dec-d01-real-estate-liquidation-strategy-option-a-vs-option-b)
  - [DEC-E01: Single-Asset Optimization Formula and Override Comparability](#dec-e01-single-asset-optimization-formula-and-override-comparability)
  - [DEC-F01: Safety Layer Allocation, Caps, Redistribution, and Shortfall](#dec-f01-safety-layer-allocation-caps-redistribution-and-shortfall)
  - [DEC-G01: Stability Check and Churn Control Ordering](#dec-g01-stability-check-and-churn-control-ordering)
  - [DEC-H01: Confidence Score Metric and Scale Consistency](#dec-h01-confidence-score-metric-and-scale-consistency)
  - [DEC-I01: Output Contract, Action Bands, and Empty Portfolio Semantics](#dec-i01-output-contract-action-bands-and-empty-portfolio-semantics)
  - [DEC-J01: Input Convention Standardization (Drawdown, Tax Rate, Horizon)](#dec-j01-input-convention-standardization-drawdown-tax-rate-horizon)
- [Dependency overview](#dependency-overview)
- [Approval workflow](#approval-workflow)
- [Questions the source documents do not answer](#questions-the-source-documents-do-not-answer)
- [Decision log](#decision-log)

---

## Priority 1: DEC-A01 and DEC-B01

### DEC-A01: SellScore Directionality and Factor Contribution Signs

**Owner per register:** Head of Quantitative Research (Decision Status Summary Matrix, "Primary Stakeholder").

**Approval status line per register:** PENDING FINANCE SIGN-OFF (the per-decision "Approval Status" line). The matrix owner and the status-line owner differ. This pack reproduces both and does not reconcile them.

**Register matrix topic:** SellScore Factor Signs. **Blocker per matrix:** YES - Direct Blocker for Scoring.

**Specification reference (register):** Section 11 (page 3), Section 21A (page 8), Section 23 (page 9).

**Exact question requiring sign-off (register, proposed for approval):**

> Should `Tax_i_norm` and `OC_i_norm` have negative signs in `SellScore` so that assets with higher tax liabilities and higher opportunity costs are protected from liquidation, or does the desk intend a positive sign for tax-loss harvesting / another objective?

**Source-backed facts**

- Register DEC-A01: Section 11 states that a higher `SellScore` means the asset is more attractive to sell. It lists positive terms for `L_norm`, `Risk_norm`, `Tax_norm`, `LP_norm` and `OC_norm`, and a negative term for `AdjReturn_norm`, each multiplied by its weight (`w_L`, `w_R`, `w_T`, `w_P`, `w_OC`, `w_E`).
- Register DEC-A01: Section 21A mirrors the positive signs for the Tax and Opportunity Cost contributions.
- Register DEC-A01: Section 23 ("CORE PRINCIPLE") states the decision as Future Potential (`AdjReturn`) minus Risk, minus Liquidity cost, minus Tax impact (the register's excerpt continues with an ellipsis).
- Register DEC-A01: if a higher `SellScore` means "sell this asset first", the positive `w_T * Tax_norm` and `w_OC * OC_norm` terms penalize low-tax and low-opportunity-cost assets. That prioritizes assets with the highest capital gains tax liability and the highest lost future earnings.
- Register DEC-A01, why it matters: sign reversal changes liquidation recommendations. An inverted tax sign causes high-tax-liability assets to be liquidated before zero-tax assets, which triggers unnecessary capital gains tax for clients.
- Phase 1 doc, section 6 item 1 lists this as a deferred decision ("Sign conventions must be confirmed").
- Foundations doc: `prepare_factors` "applies no signs, weights, thresholds, or unit conversions". No SellScore formula or sign code exists.
- Register: status is PENDING. None of the 11 decisions is approved.

**Questions for sign-off**

- The register question above (proposed).
- **Reviewer-added question, not in source (RQ-A01-1):** The register question asks only about the `Tax` and `OC` signs. Should the decision also confirm, term by term, the signs the register lists for `L_norm`, `Risk_norm`, `LP_norm` and `AdjReturn_norm`, or are those accepted as stated in Section 11?
- **Reviewer-added question, not in source (RQ-A01-2):** If the answer is a positive sign "for tax-loss harvesting / another objective", where is that objective specified so it can be tested? The register does not say.

**Options stated in source (all proposed, none approved)**

- *Interpretation A (Tax and OC penalize selling; the register labels it "Economically Rational"):* high tax and high opportunity cost make an asset less desirable to sell, so the formula subtracts them:
  `SellScore_i = w_L*L_norm + w_R*Risk_norm + w_P*LP_norm - w_T*Tax_norm - w_OC*OC_norm - w_E*AdjReturn_norm`
- *Interpretation B (Section 11 literal):* the engine treats high tax and high opportunity cost as positive contributors to selling (for example reading `Tax` as "tax harvesting priority", or assuming Section 11 overrides Section 23).
- *Interpretation C (inverted SellScore minimization):* `SellScore` represents retention desirability (higher means keep), so the engine minimizes `SellScore` when liquidating.
- Register-stated consequences: B leads to severe tax inefficiency. C requires inverting all sort orders in Section 15.1. A aligns with wealth management fiduciary standards but contradicts the literal text of Section 11. These are the register's statements, not a preference of this pack.
- Proposed architecture (not approved, not in code): a `SellScoreFormulaStrategy` protocol with per-factor sign `s_k` in {+1, -1}, where `C_(i,k) = s_k * w_k * X_(i,k,norm)` and `BaseSellScore_i` is the sum over `k`. The register names two strategies, `Section11LiteralStrategy` and `FiduciaryCostPenaltyStrategy`. The foundations doc lists "Domain Protocols (for example a SellScore formula strategy)" under "Intentionally not implemented".

**Implementation impact and dependencies**

- Blocks the SellScore formula and factor contributions (foundations doc, decision status table).
- Test plan, tagged `Requires Approval (DEC-A01 signs)`: `test_sell_score_calculation_invariants`.
- Foundations doc: `FactorWeights` rejects negative values on the assumption that signs are applied elsewhere. That non-negative rule "must be revisited if that decision encodes sign in the weights".
- Foundations doc: any component that needs this policy must obtain it through `PolicyRegistry.require(DecisionId.DEC_A01)`, which raises `PolicyNotConfiguredError` if it was not supplied. No default is assumed.
- Register DEC-B02 states that the sign of the opportunity-cost term "is itself pending under DEC-A01". Register DEC-E01 uses "identical factor terms and directionality as `AdjSellScore`" in its proposed form. The E01 direction therefore appears to depend on this decision **(reviewer-observed)**.
- Foundations doc: DEC-A01 alone is not sufficient. DEC-B01, DEC-B02 and DEC-J01 are also needed before the SellScore component can be built.

**Evidence or owner input needed**

- Source-stated: Finance's answer to the question above. The register question allows a positive sign for tax-loss harvesting or another objective.
- Source-stated: owner sign-off. The matrix names the Head of Quantitative Research. The status line names Finance.
- Reviewer-added: a reference (specification section, desk policy, or written statement) that supports the chosen answer, so the register can record it.

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-B01: Market Regime Weight Normalization and Sum Discrepancy

**Owner per register:** Quant Finance Team (matrix "Primary Stakeholder").

**Approval status line per register:** PENDING QUANT / FINANCE SIGN-OFF. The matrix owner and the status-line owner differ. This pack reproduces both and does not reconcile them.

**Register matrix topic:** Regime Weight Sum (RISK_OFF). **Blocker per matrix:** YES - Blocker for Weight Config.

**Specification reference (register):** Section 7 (page 2), Section 8 (page 2-3).

**Exact question requiring sign-off (register, proposed for approval):**

> Should `RISK_OFF` weights be normalized to sum to 1.00 unconditionally across all urgency levels (`WeightNormalizationPolicy.UNCONDITIONAL`), or should specific individual factor weights (`w_T`, `w_OC`) be revised for the `RISK_OFF` regime, or should raw 1.15 weights be retained when `TU > 7`?

**Source-backed facts (weights as listed in the register)**

| Profile | w_L | w_R | w_T | w_P | w_OC | w_E | Sum |
|---|---|---|---|---|---|---|---|
| Base (Section 7) | 0.25 | 0.20 | 0.15 | 0.15 | 0.15 | 0.10 | 1.00 |
| `RISK_ON` (Section 8) | 0.20 | 0.15 | 0.15 | 0.10 | 0.15 | 0.25 | 1.00 |
| `RISK_OFF` (Section 8) | 0.30 | 0.30 | 0.15 | 0.20 | 0.15 | 0.05 | 1.15 |

- Register DEC-B01: Section 9 states that re-normalization occurs if `TU <= 7`. It does not say whether the `RISK_OFF` base weights must be re-normalized when `TU > 7`.
- Register DEC-B01, why it matters: if `RISK_OFF` sums to 1.15 while `NEUTRAL` and `RISK_ON` sum to 1.00, scores across regimes cannot be compared. The Section 14 threshold bands for `alpha_i` (register: ">= 0.70, 0.40, < 0.40") are distorted. The intelligence adjustment caps (plus or minus 0.15) have unequal relative power.
- Phase 1 doc, section 6 item 2 lists this as deferred ("Confirm whether Section 9 weight re-normalization runs unconditionally").
- Foundations doc: `FactorWeights` supplies "no default weights, no regime tables, no sum-to-one requirement, and no rescaling". It accepts any validated non-negative set with a positive finite total.
- Register: status is PENDING.

**Questions for sign-off**

- The register question above (proposed).
- **Reviewer-added question, not in source (RQ-B01-1):** Interpretation B (below) says the Section 8 `RISK_OFF` values for `w_T` and `w_OC` "were meant to be reduced" and that this "requires quantitative research calibration". Who supplies and approves the revised weight matrix, and in what form? The register's `EXPLICIT_REVISION` entry says "an externally approved revised weight matrix" without naming the source.
- **Reviewer-added question, not in source (RQ-B01-2):** The register discusses `TU > 7` for `RISK_OFF`. Should the sign-off also state, for completeness, that `NEUTRAL` and `RISK_ON` (both listed as summing to 1.00) need no normalization decision, so the record is explicit?

**Options stated in source (all proposed, none approved)**

- *Interpretation A (unconditional re-normalization):* normalize regime weights to sum to 1.00 across all regimes and urgency levels, `w_k <- w_k / sum(w)`. The register gives the `RISK_OFF` result as approximately `w_L` 0.2609, `w_R` 0.2609, `w_T` 0.1304, `w_P` 0.1739, `w_OC` 0.1304, `w_E` 0.0435.
- *Interpretation B (revised weight profile):* the PDF values for `w_T` and `w_OC` in `RISK_OFF` were meant to be reduced. The register's example is `w_T` 0.075 and `w_OC` 0.075, summing to 1.00.
- *Interpretation C (literal specification as is):* retain the raw weights summing to 1.15 whenever `TU > 7`, and re-normalize only when `TU <= 7` as Section 9 specifies.
- Register-stated consequences: C violates weight convexity and corrupts score-based dynamic allocation. A preserves factor proportions deterministically. B requires quantitative research calibration.
- Proposed architecture (not approved, not in code): a `WeightNormalizationPolicy` strategy with `UNCONDITIONAL`, `CONDITIONAL_ON_URGENCY` (re-normalize only when `TU <= 7`) and `EXPLICIT_REVISION` (ingests an externally approved revised weight matrix). The register says the engine selects no default until Finance confirms.

**Implementation impact and dependencies**

- Blocks the regime weight tables and normalization (foundations doc, decision status table).
- Test plan, tagged `Requires Approval`: `test_weight_config_risk_off_policy` (DEC-B01), `test_regime_risk_off_high_urgency` (DEC-B01/B02/C01) and `test_regime_risk_off_low_urgency` (DEC-B01/C01). The latter two are also labelled "proposed literal interpretation".
- Test plan rows for `NEUTRAL` and `RISK_ON` weight configuration are marked "Confirmed by PDF" and do not depend on this decision.
- Register DEC-B02 applies the Section 9 urgency adjustment and re-normalization, and its `RISK_OFF` example starts from the regime weights. Register DEC-C01 asks whether the intelligence layer applies together with the Section 8 and 9 weight adjustments. Reading these as dependencies of B02 and C01 on this decision is **(reviewer-observed)**; the test plan tags `test_regime_risk_off_high_urgency` with B01/B02/C01 and `test_regime_risk_off_low_urgency` with B01/C01.
- Foundations doc: no sum-to-one rule exists in `FactorWeights`, so any normalization policy has to be added by a later component after approval.
- Foundations doc: DEC-B01 alone is not sufficient for the SellScore component (see DEC-A01).

**Evidence or owner input needed**

- Source-stated: Finance and quantitative research answer to the question above. The register says Interpretation B "requires quantitative research calibration".
- Source-stated: owner sign-off. The matrix names the Quant Finance Team. The status line names Quant and Finance.
- Reviewer-added: if the revised-weights option is chosen, the full approved weight matrix as a reviewed artifact.

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

## Priority 2: register of the remaining nine decisions

Each entry uses the same labels in compact form. Where the test plan has no scenario tagged for a decision, the entry says so.

### DEC-B02: Urgency Weight Adjustment Interaction with Regime Weights

**Owner per register:** Quant Finance Team. **Approval status line:** PENDING FINANCE SIGN-OFF.

**Matrix topic:** Urgency Weight Zero Floor / Residual Return Sensitivity (OC term). **Blocker per matrix:** Minor (Proposed, not approved: floor configuration).

**Specification reference (register):** Section 9 (page 3).

**Exact question (register, proposed for approval):**

> Is eliminating only the direct adjusted-return term (driving `w_E` to exactly 0.00 in high-urgency `RISK_OFF`, `TU <= 7`) intended behavior? Is the residual return sensitivity through the opportunity-cost term (`OC = mu * V`, `w_OC = 0.15`) acceptable, or should return influence be removed entirely? Should a non-zero floor on `w_E` be enforced?

**Source-backed facts**

- Register: Section 9 says if `TU <= 7`, `w_L += 0.10` and `w_E -= 0.05`, then re-normalize all weights to sum to 1. In `RISK_OFF`, `w_E` is already 0.05, so the adjustment drives it to 0.00 and removes the direct term `-(w_E * AdjReturn_norm)`.
- Register: setting `w_E = 0.00` removes only the direct adjusted-return component. Expected return still enters through the opportunity-cost term because `OC = mu * V` (`calculate_opportunity_cost` in `src/liquidation/calculations.py`) and `w_OC` stays at 0.15 in `RISK_OFF` before re-normalization. Removing all return sensitivity would additionally require `w_OC = 0` or a change to the OC definition. The register calls that a separate policy question, and says the sign of the OC term is pending under DEC-A01.
- Register consequence: confirmation is needed so test expectations for `TU <= 7` in `RISK_OFF` are deterministic.

**Options stated in source (all proposed, none approved)**

- *Interpretation A:* allow `w_E = 0.00` in high-urgency `RISK_OFF`. The direct AdjReturn term is dropped, and return influence remains only through the OC term.
- *Interpretation B:* impose a floor on `w_E` (the register's example is `min w_E = 0.02`).
- *Interpretation C:* the urgency adjustment applies as a multiplicative tilt rather than additive increments.

**Implementation impact and dependencies**

- Blocks urgency-adjusted weights (foundations doc, decision status table). The foundations doc also lists it as needed beside DEC-A01 and DEC-B01 for the SellScore component.
- Test plan, tagged `Requires Approval`: `test_regime_risk_off_high_urgency` (DEC-B01/B02/C01). `test_weight_config_urgency_adjustment` ("Confirmed by PDF (Sec 9)"), `test_regime_risk_on_high_urgency` ("Confirmed by PDF (Sec 8 & 9)") and `test_regime_neutral_high_urgency` ("Confirmed by PDF (Sec 9)") are not tagged.
- Depends on DEC-A01 for the OC sign (per register: the sign "is itself pending under DEC-A01"). Depends on DEC-B01 **(reviewer-observed)**: the register's ambiguity is stated for `RISK_OFF` weights, and the test plan tags `test_regime_risk_off_high_urgency` with B01/B02/C01.

**Evidence or owner input needed**

- Source-stated: Finance answer on the three sub-questions in the register question.
- **Reviewer-added question, not in source (RQ-B02-1):** Interpretation C gives no parameters for the "multiplicative tilt". If it is chosen, who supplies them?

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-C01: Intelligence Layer Context Adjustments and Thresholds

**Owner per register:** Product Lead. **Approval status line:** PENDING PRODUCT SIGN-OFF.

**Matrix topic:** Intelligence Layer Interaction. **Blocker per matrix:** Moderate (Affects scoring overlay).

**Specification reference (register):** Section 12 (page 3-4), Section 12A (page 4).

**Exact question (register, recommended clarification):**

> Confirm whether the intelligence layer adjustments in Section 12 should apply concurrently with the weight adjustments in Section 8 and 9, and confirm that the `LP_i > 0.6` condition evaluates raw `LP_i`.

**Source-backed facts**

- Register: the intelligence layer adds increments to `SellScore_i`. If `TU <= 7`, add `0.05 * L_norm`. If `LP_i > 0.6`, add `0.05 * LP_norm`. If `MarketState = RISK_OFF`, add `0.05 * Risk_norm`. A real estate term (see DEC-D01). A cap of `|Delta_i| <= 0.15`.
- Register ambiguities: whether these are additive on top of weights that already account for urgency (Section 9) and regime (Section 8). Whether `LP_i > 0.6` is checked on raw `LP_i` (decimal in 0 to 1) or on `LP_norm`. Whether the cap clips before or after stability checks.
- Register, why it matters: double-counting urgency and risk-off (in factor weights and in the intelligence layer) can overly penalize equities during brief market dips.
- Phase 1 doc, section 6 item 3 says to confirm "production values and applicability" of the 0.05 modifiers, the `LP > 0.6` threshold and the plus or minus 0.15 cap.

**Options stated in source (all proposed, none approved)**

- *Interpretation A:* literal implementation. Apply adjustments additively on top of adjusted weights, check raw `LP_i > 0.6`, clip at plus or minus 0.15.
- *Interpretation B:* the intelligence layer was intended as an alternative overlay when dynamic weights are disabled.

**Implementation impact and dependencies**

- Blocks the intelligence layer adjustments (foundations doc).
- Test plan, tagged `Requires Approval (DEC-C01)`: `test_intelligence_urgency_boost`, `test_intelligence_loss_prob_penalty`, `test_intelligence_regime_risk_off`, `test_intelligence_overlay_bounds_reachable`; and with B01 (and B02 for the first): `test_regime_risk_off_high_urgency`, `test_regime_risk_off_low_urgency`. Several are labelled "proposed literal interpretation". `test_intelligence_cap_upper_bound` and `test_boundary_max_loss_probability` mention DEC-C01 but are marked "Confirmed by PDF" for the clip and AdjReturn assertions.
- The register asks whether the intelligence layer applies concurrently with the Section 8 and 9 weight adjustments. Reading these as dependencies on DEC-B01 and DEC-B02 is **(reviewer-observed)**; the test plan tags `test_regime_risk_off_high_urgency` with B01/B02/C01. Depends on DEC-D01 (item 4 of the register's list, "see DEC-D01"). The clip-versus-stability ordering touches DEC-G01 (Section 13).

**Evidence or owner input needed**

- Source-stated: Product answer on concurrency and raw-versus-normalized `LP`.
- **Reviewer-added question, not in source (RQ-C01-1):** Phase 1 section 6 item 3 asks for confirmation of the 0.05 modifiers, the 0.6 threshold and the 0.15 cap values themselves. The register question covers only concurrency and raw `LP`. Do the values need separate sign-off?

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-D01: Real Estate Liquidation Strategy (Option A vs. Option B)

**Owner per register:** Wealth Product Lead. **Approval status line:** PENDING PRODUCT & DESK SIGN-OFF.

**Matrix topic:** Real Estate Option A vs B. **Blocker per matrix:** Moderate (Proposed, not approved: configurable policy, no production default until Product signs off).

**Specification reference (register):** Section 12 (page 4).

**Exact question (register, recommended clarification):**

> Which real estate liquidation policy should be established as the mandate default (`PROTECT_ILLIQUID` / Option A vs. `BIG_TICKET_LIQUIDATION` / Option B), or should it remain mandate-configurable?

**Source-backed facts**

- Register: the specification presents two mutually exclusive options and says "Choose ONE option for production and keep it consistent." Option A: for real estate, `AdjSellScore -= 0.05 * (1 - L_norm)` (illiquid real estate slightly protected). Option B: `AdjSellScore += 0.05 * (1 - L_norm)` (illiquid real estate more likely to be sold in one shot). The register's excerpt labels Option A "(default)".
- Register consequences: Option B without an operational real estate disposition desk would recommend liquidating illiquid property within days. Option A prevents large single-ticket real estate sales even when appropriate for high-net-worth real estate mandates.
- Register: `IntelligenceAdjustmentService` accepts a policy parameter and "does not hardcode Option A as an approved default".
- Phase 1 doc, section 6 item 4 describes Option A as the "default" and asks Product/Finance to choose. The register does not treat that label as an approval.

**Options stated in source (all proposed, none approved)**

- *Interpretation A:* Option A (`RealEstateStrategyPolicy.PROTECT_ILLIQUID`), with `Delta = -0.05 * (1 - L_norm)`.
- *Interpretation B:* Option B (`RealEstateStrategyPolicy.BIG_TICKET_LIQUIDATION`), with `Delta = +0.05 * (1 - L_norm)`.
- *Interpretation C (configurable policy, proposed architecture, not approved):* an explicit `RealEstateStrategyPolicy` enum (`PROTECT_ILLIQUID`, `BIG_TICKET_LIQUIDATION`, `NEUTRAL`) passed through portfolio mandate configuration, with no production default until Product confirms.

**Implementation impact and dependencies**

- Blocks real estate handling (foundations doc).
- Test plan, tagged `Requires Approval (DEC-D01)`: `test_intelligence_real_estate_protect_policy`, `test_intelligence_real_estate_big_ticket_policy`. `test_intelligence_overlay_bounds_reachable` (DEC-C01) also covers a real estate fixture under each option.
- Feeds DEC-C01 (item 4 of its list of increments).

**Evidence or owner input needed**

- Source-stated: Product and desk answer. The register's consequences point to whether an operational real estate disposition desk exists.
- **Reviewer-added question, not in source (RQ-D01-1):** The register lists a `NEUTRAL` enum value but gives no formula for it. If configurable policy is chosen, is `NEUTRAL` a zero adjustment? The sources do not say.
- **Reviewer-added question, not in source (RQ-D01-2):** Phase 1 describes Option A as "default" and the register says no default is approved. Should the sign-off state explicitly that the Phase 1 wording is superseded?

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-E01: Single-Asset Optimization Formula and Override Comparability

**Owner per register:** Quant Finance Team. **Approval status line:** PENDING QUANT SIGN-OFF.

**Matrix topic:** Single-Asset Formula Consistency. **Blocker per matrix:** YES - Blocker for Override Logic.

**Specification reference (register):** Section 17 (page 6), Section 17.1 (page 6-7).

**Exact question (register, proposed for approval):**

> Should single-asset optimization select the asset maximizing `AdjSellScore` among assets with `V_i >= R`, and override the multi-asset plan only when `SingleScore_i* > MultiScore + delta`, where `MultiScore = sum_i (SellAmount_i / R) * AdjSellScore_i`? Please also confirm the score-versus-cost direction and that `delta` is comparable on this scale.

**Source-backed facts**

- Register: for an asset with `V_i >= R`, `SingleScore_i = w_L*L_norm + w_T*Tax_norm + w_R*Risk_norm - w_E*AdjReturn_norm`, with `i* = argmin_i SingleScore_i`. Override if `SingleCost + delta < MultiCost`, where `MultiCost = sum_i (SellAmount_i / R) * SellScore_i`.
- Register ambiguities: (1) Section 11 says a higher `SellScore` is more attractive to sell, but Section 17 uses `argmin`, so with positive liquidity and risk terms it selects the lowest liquidity and lowest risk asset. (2) `SingleScore` omits `w_P * LP_norm` and `w_OC * OC_norm`, so `SingleCost` is not numerically comparable to `MultiCost`. (3) `delta = 0.05` is compared against score aggregates that are not dimensionally compatible.
- Register, why it matters: an override based on an inverted, truncated formula can liquidate an illiquid, low-return asset and cancel a well-diversified multi-asset plan.
- Phase 1 doc, section 6 item 5 lists the same reconciliation need.

**Options stated in source (all proposed, none approved)**

- *Interpretation A (proposed score-based form):* `SingleScore` uses identical factor terms and directionality as `AdjSellScore`, choosing `i* = argmax_i AdjSellScore_i` among assets with `V_i >= R`. Override only if `SingleScore_i* > MultiScore + delta`. The register includes a worked example and an "incorrect form to avoid" (`MultiScore - delta`), and says that accepting a worse-scoring single-asset plan would need a separate explicit policy decision and "is not proposed here". See the register for the worked example.
- *Interpretation B:* the "Cost" wording implies `argmin` was intended for a cost-minimization function, and the Section 17 factor signs were copy-pasted without inversion.
- **Still pending QUANT sign-off (register):** the final override rule, the score-versus-cost direction, the `argmax` versus `argmin` choice, and whether `delta = 0.05` is comparable on the chosen score scale.

**Implementation impact and dependencies**

- Blocks the single-asset score and override check (foundations doc).
- Test plan: no scenario is tagged `Requires Approval (DEC-E01)`. The test plan has no single-asset override scenario.
- Appears to depend on DEC-A01 for direction and signs, via the register's "identical factor terms and directionality as `AdjSellScore`" wording **(reviewer-observed)**. Uses `SellScore` for `MultiCost`, so it also relies on the DEC-A01, DEC-B01 and DEC-B02 outputs **(reviewer-observed)**.

**Evidence or owner input needed**

- Source-stated: quantitative sign-off on the four pending items above.
- **Reviewer-added question, not in source (RQ-E01-1):** The register says `delta = 0.05` comparability is pending. What evidence (for example the score range on the approved scale) would the quantitative owner accept to confirm it?

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-F01: Safety Layer Allocation, Caps, Redistribution, and Shortfall

**Owner per register:** Risk Management. **Approval status line:** PENDING PRODUCT & RISK SIGN-OFF.

**Matrix topic:** Allocation Shortfall & Safety Caps. **Blocker per matrix:** YES - Blocker for Allocation.

**Specification reference (register):** Section 15.2 (page 5), Section 16.1 to 16.3 (page 5-6).

**Exact question (register, recommended clarification):**

> When safety caps (80% concentration cap, 2-class survival) prevent raising the full required amount `R`, should the engine output a partial liquidation with an explicit `SHORTFALL` status, or automatically relax `alpha_i` bands?

**Source-backed facts**

- Register: Section 16.1 caps any asset class at 80% of `TotalSell`. Section 16.2 redistributes `ExcessSell` to remaining eligible assets up to `V_i * alpha_i`. Section 16.3 requires at least 2 asset classes to keep `V_after_sell > 0`, and curtails a sale that would wipe out the penultimate class. Section 15.2 says, "If Remaining > 0: re-run with relaxed constraints, or flag to advisor/user".
- Register ambiguities: (1) when remaining assets cannot absorb `ExcessSell`, does the engine violate the 80% cap, relax `alpha_i`, or declare a cash shortfall? (2) does the Section 16.3 curtailment allow a shortfall below `R`? (3) which fallback in Section 15.2 is automated?
- Register, why it matters: silently generating `sum(SellAmount_i) < R` without a structured shortfall notification leaves the user without enough cash.
- Phase 1 doc, section 6 item 6 lists the same items.

**Options stated in source (all proposed, none approved)**

- *Interpretation A (strict target, advisory fallback):* enforce caps strictly. On shortfall, return the partial plan with a structured `ShortfallWarning(requested=R, allocated=TotalSell, shortfall=R - TotalSell)`, and do not auto-relax constraints without user consent.
- *Interpretation B (auto-relax):* incrementally relax `alpha_i` (the register's example is up to 1.0) before failing.

**Implementation impact and dependencies**

- Blocks allocation safety constraints and the shortfall fallback (foundations doc).
- Test plan: no scenario is tagged `Requires Approval (DEC-F01)`. The test plan has no allocation or shortfall scenario.
- Feeds DEC-I01: the register's DEC-I01 Interpretation A lists `shortfall` and `status` as summary metadata. DEC-G01 states that post-allocation churn filtering creates artificial shortfalls. The register's DEC-B01 says the Section 14 `alpha_i` bands are distorted by the weight sum, so F01's use of `alpha_i` is linked to DEC-B01 **(reviewer-observed)**.

**Evidence or owner input needed**

- Source-stated: Product and Risk answer on partial plan with `SHORTFALL` versus automatic relaxation.
- **Reviewer-added question, not in source (RQ-F01-1):** If a partial plan is returned, who is notified and what is the expected follow-up? The register names an "advisor/user" flag in Section 15.2 but does not define the process.

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-G01: Stability Check and Churn Control Ordering

**Owner per register:** Compliance & Operations. **Approval status line:** PENDING RISK & COMPLIANCE SIGN-OFF.

**Matrix topic:** Stability / Churn Ordering. **Blocker per matrix:** Moderate (Proposed, not approved: upfront filter).

**Specification reference (register):** Section 13 (page 4), Section 18 (page 7).

**Exact question (register, recommended clarification):**

> Should churn controls (`MinHoldingPeriod < 14d`, `CooldownAfterSell < 7d`) filter assets upfront in Section 10 eligibility so that the allocation engine plans over available assets, or apply as a post-allocation override?

**Source-backed facts**

- Register: Section 13 marks an asset `STABLE` if `|AdjSellScore_i - previous_score_i| < 0.10`, and STABLE assets are deprioritized into a second-tier bucket during allocation. Section 18 forces `HOLD` (`SellAmount_i = 0`) if holding period is under 14 days or the last sell was under 7 days ago, and treats a score change under 0.10 as `STABLE`.
- Register ambiguity: whether Section 18 filtering happens at eligibility (Section 10), at sorting (Section 15.1, a zero-allocation bucket), or after allocation.
- Register, why it matters: filtering churn-blocked assets after allocation creates artificial cash shortfalls and corrupts proportional redistribution. Filtering before allocation lets the loop solve for `R` over tradable assets.
- Foundations doc: eligibility filtering is intentionally not implemented, because Section 10 interacts with DEC-G01 and DEC-I01.
- Phase 1 doc, section 6 item 7 asks to clarify the ordering between Section 10 eligibility, Section 13 `STABLE` deprioritization, Section 15 to 17 allocation and override, and Section 18 forced `HOLD`.

**Options stated in source (all proposed, none approved)**

- *Interpretation A (upfront eligibility filter; the register labels it "Proposed, Not Approved"):* assets with holding period under 14 days or last sell under 7 days are excluded in Section 10 (`SA_i = 0`) so they never consume allocation quotas.
- *Interpretation B (post-allocation filter):* zero out amounts after allocation, as Section 18 is written ("before final SellAmount is confirmed").

**Implementation impact and dependencies**

- Blocks stability and churn control, and eligibility filtering (foundations doc).
- Test plan: no scenario is tagged `Requires Approval (DEC-G01)`. `test_error_no_eligible_assets` (Section 10) is marked "Confirmed by PDF" and is related but untagged.
- Linked to DEC-I01 and Section 10 eligibility (foundations doc), and to DEC-F01 through the shortfall effect of post-allocation filtering (register).

**Evidence or owner input needed**

- Source-stated: Risk and Compliance answer on where churn filtering sits.
- **Reviewer-added question, not in source (RQ-G01-1):** The register question covers the Section 18 churn rules. The `STABLE` second-tier ordering from Section 13 is listed in Phase 1 section 6 item 7 but is not part of the register question. Does it need its own sign-off?

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-H01: Confidence Score Metric and Scale Consistency

**Owner per register:** Data Science / ML Team. **Approval status line:** PENDING QUANT RESEARCH SIGN-OFF.

**Matrix topic:** Confidence Score Definition. **Blocker per matrix:** Minor (Proposed, not approved: normalized-factor placeholder).

**Specification reference (register):** Section 20 (page 7).

**Exact question (register, proposed for approval):**

> Should the Phase 2 baseline confidence score compute variance over normalized metrics `variance(AdjReturn_norm, LP_norm, Risk_norm)`, or does the quantitative research team have an updated confidence formulation? Is the variance a sample variance (divide by `n - 1`) or a population variance (divide by `n`)?

**Source-backed facts**

- Register: `raw_conf_i = 1 - variance(AdjReturn_i, LP_i, Risk_i)` and `Confidence_i = max(0, min(1, raw_conf_i))`. The specification flags the formula as a "simple placeholder" that "can be refined later with ML".
- Register: the three inputs have different dimensions (annualized return, a probability in 0 to 1, and a composite volatility metric), so the variance "has no clear statistical meaning". The specification does not say whether variance is sample or population, and that choice changes the result.
- Register: Phase 1 does not constrain `AdjReturn_i` or `Risk_i` to 0 to 1 (`calculate_adjusted_return`, `calculate_risk` in `src/liquidation/calculations.py`, and `src/liquidation/schemas.py`). Only if all three inputs lie in 0 to 1 does the register give bounds on `raw_conf_i`: at least 7/9 for population variance and at least 2/3 for sample variance. The register says this concern is conditional on that range assumption.
- Phase 1 doc, section 6 item 8 notes the formula mixes heterogeneous units.

**Options stated in source (all proposed, none approved)**

- *Interpretation A:* implement the literal formula as a documented baseline placeholder until ML replacement.
- *Interpretation B:* compute variance over normalized factors (`AdjReturn_norm`, `LP_norm`, `Risk_norm`).
- *Interpretation C:* replace it with a data completeness / signal dispersion metric.

**Implementation impact and dependencies**

- Blocks the confidence computation (foundations doc).
- Test plan: no scenario is tagged `Requires Approval (DEC-H01)`. The test plan has no confidence-score scenario.
- Interpretation B uses normalized `Risk` values, and the foundations doc says the RISK column is provisional until DEC-J01 is decided **(reviewer-observed link to DEC-J01)**.

**Evidence or owner input needed**

- Source-stated: quantitative research answer, including whether an updated confidence formulation exists, and sample versus population variance.

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-I01: Output Contract, Action Bands, and Empty Portfolio Semantics

**Owner per register:** Frontend & API Gateway Lead. **Approval status line:** PENDING PRODUCT & FRONTEND SIGN-OFF.

**Matrix topic:** Output Schema & HOLD Semantics. **Blocker per matrix:** Moderate (Affects response DTO).

**Specification reference (register):** Section 10 (page 3), Section 21 (page 8).

**Exact question (register, recommended clarification):**

> Should the output payload return all portfolio assets including `HOLD` holdings, or only active execution allocations (`SellAmount > 0`) with portfolio-level summary metadata?

**Source-backed facts**

- Register: Section 21 outputs, for each asset with `SellAmount_i > 0`, `[asset_id, class, SellAmount, SellPercentage, Action, AdjSellScore, Confidence, Reason]`. Action is one of `SELL`, `PARTIAL`, `HOLD` with the bands ">= 0.70 = SELL, 0 < x < 0.70 = PARTIAL, 0 = HOLD".
- Register conflict: if the output only lists assets with `SellAmount_i > 0`, no returned asset can have `Action_i = HOLD`.
- Register ambiguity 2: what to return for 0 assets, or for an empty eligible set. Section 10 says "Return: HOLD (no eligible assets to liquidate)".
- Foundations doc: an empty input to `prepare_factors` returns an empty table. What an empty portfolio should produce is part of DEC-I01 and is not decided.
- Phase 1 doc, section 6 item 9 also asks to "finalize `SellPercentage` band boundaries".

**Options stated in source (all proposed, none approved)**

- *Interpretation A (execution output plus summary):* return a plan with `allocations` (only non-zero trades, `SELL` and `PARTIAL`) plus an optional `hold_holdings` list or summary metadata (`total_liquidated`, `shortfall`, `status`).
- *Interpretation B (full portfolio view):* return every portfolio asset with its computed action (`SELL`, `PARTIAL`, `HOLD`).

**Implementation impact and dependencies**

- Blocks the final decision and explanation output (foundations doc).
- Test plan, tagged `Requires Approval (DEC-I01)`: `test_error_empty_portfolio_scoring` ("Returns empty scoring result or raises `NoEligibleAssetsError` deterministically"). `test_error_no_eligible_assets` (Section 10) is marked "Confirmed by PDF".
- Linked to DEC-F01 (shortfall and status in the summary metadata) and DEC-G01 and Section 10 eligibility (foundations doc).

**Evidence or owner input needed**

- Source-stated: Product and frontend answer. The register notes that client UIs and downstream order-routing systems need a deterministic schema.
- **Reviewer-added question, not in source (RQ-I01-1):** The register's Action band text uses `x` without naming the quantity (it could be a score, a fraction, or a sell percentage). Which quantity is the band applied to, and does this sign-off cover the band boundaries (Phase 1 section 6 item 9)?

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

### DEC-J01: Input Convention Standardization (Drawdown, Tax Rate, Horizon)

**Owner per register:** Data Engineering. **Approval status line:** PENDING DATA ENGINEERING & FINANCE SIGN-OFF.

**Matrix topic:** Upstream Decimal Units. **Blocker per matrix:** YES - Blocker for Engine Inputs.

**Specification reference (register):** Section 3 (page 1), Section 19 (page 7).

**Exact question (register, recommended clarification):**

> Can Finance and Data Engineering formally confirm that all upstream financial feeds will provide `tax_rate`, `rebalance_threshold`, and `max_drawdown` as non-negative decimal fractions (e.g. 0.15 for 15%)?

**Source-backed facts**

- Register, four sub-questions: (1) `max_drawdown` positive magnitude (0.25) or negative drawdown (-0.25)? (2) `tax_rate` decimal fraction (0.15) or percentage (15.0)? (3) `rebalance_threshold` decimal fraction (0.05) or percentage points (5.0)? (4) is the `expected_return` horizon annualized, monthly, or horizon-matched to urgency `TU`?
- Register, why it matters: Phase 1 relaxed input validation to avoid locking assumptions, but formulas like `0.5*sigma + 0.5*DD` and `G*T` give wildly wrong results if percentages enter decimal formulas.
- Phase 1 doc, section 5.1: Phase 1 does not reject negative `max_drawdown` or apply `abs(DD)`. `tax_rate` enforces `>= 0.0` without an upper bound or percentage conversion. `rebalance_threshold` is not locked to 0 to 1. Section 5.2 assumes `expected_return` uses a consistent horizon across assets in a request.
- Foundations doc, DEC-J01 caveat: the raw and normalized RISK, TAX and OPPORTUNITY_COST columns in a `FactorTable` are provisional. They carry the unresolved conventions through unchanged. When this is decided, those columns can change meaning, and the min-max result is recomputed rather than inverted or rescaled.

**Options stated in source (proposed, not approved)**

- The register lists one proposal: standardize on strict decimal units at all internal calculation boundaries. `max_drawdown` as a non-negative magnitude in 0 to 1 "or decimal scale". `tax_rate` and `rebalance_threshold` as decimal fractions in 0 to 1. `expected_return` as an annualized decimal fraction.

**Implementation impact and dependencies**

- Blocks unit and sign conversions of inputs (foundations doc). Needed before RISK, TAX and OPPORTUNITY_COST are valid scoring inputs (foundations doc, "Smallest next step").
- Test plan: no scenario is tagged `Requires Approval (DEC-J01)`.
- Affects factors used by DEC-A01 (signs on Risk, Tax and OC) **(reviewer-observed)** and DEC-H01 Interpretation B **(reviewer-observed)**.

**Evidence or owner input needed**

- Source-stated: formal confirmation from Finance and Data Engineering about the upstream feeds.
- **Reviewer-added question, not in source (RQ-J01-1):** The register question covers `tax_rate`, `rebalance_threshold` and `max_drawdown`, but not sub-question 4 (the `expected_return` horizon), although the proposal text includes "annualized decimal fraction". Should the sign-off state the horizon explicitly?
- **Reviewer-added question, not in source (RQ-J01-2):** The question presupposes non-negative drawdown. If upstream feeds provide negative drawdown, who owns that decision? The register does not say.

**Stakeholder decision (Finance/Product to complete; blank means not decided)**

- [ ] Approve
- [ ] Reject
- [ ] Defer
- Approver (name, role):
- Date:
- Selected option or approved wording (written by the approver):
- Rationale (required for Reject or Defer):
- Conditions:
- Evidence reference:

---

## Dependency overview

"Register approval status line" and "Primary Stakeholder" are reproduced verbatim from the register and differ for several decisions. They are not reconciled here. The matrix "Blocker" column is verbatim from the Decision Status Summary Matrix, except that the register's em dash is written as " - ". Dependencies are only those stated in the register, test plan or foundations doc. Items marked **(reviewer-observed)** are not stated in a source.

| ID | Topic (register section title) | Primary Stakeholder (matrix) | Approval status line (register) | Blocker for Phase 2 Implementation? (matrix) | Depends on / feeds |
|---|---|---|---|---|---|
| DEC-A01 | SellScore Directionality and Factor Contribution Signs | Head of Quantitative Research | PENDING FINANCE SIGN-OFF | YES - Direct Blocker for Scoring | Feeds B02 (OC sign, per register), E01 (direction) **(reviewer-observed)**; with B01, B02, J01 needed for SellScore (foundations doc) |
| DEC-B01 | Market Regime Weight Normalization and Sum Discrepancy | Quant Finance Team | PENDING QUANT / FINANCE SIGN-OFF | YES - Blocker for Weight Config | Feeds B02 (Section 9 re-normalization) and C01 (concurrency with Section 8 and 9) **(reviewer-observed)**; with A01, B02, J01 needed for SellScore (foundations doc) |
| DEC-B02 | Urgency Weight Adjustment Interaction with Regime Weights | Quant Finance Team | PENDING FINANCE SIGN-OFF | Minor (Proposed, not approved: floor configuration) | Depends on A01 (OC sign, per register) and B01 **(reviewer-observed)**; needed for SellScore (foundations doc) |
| DEC-C01 | Intelligence Layer Context Adjustments and Thresholds | Product Lead | PENDING PRODUCT SIGN-OFF | Moderate (Affects scoring overlay) | Depends on B01, B02 (concurrency) **(reviewer-observed)** and D01 (item 4, per register); clip ordering touches G01 (Section 13) |
| DEC-D01 | Real Estate Liquidation Strategy (Option A vs. Option B) | Wealth Product Lead | PENDING PRODUCT & DESK SIGN-OFF | Moderate (Proposed, not approved: configurable policy, no production default until Product signs off) | Feeds C01 |
| DEC-E01 | Single-Asset Optimization Formula and Override Comparability | Quant Finance Team | PENDING QUANT SIGN-OFF | YES - Blocker for Override Logic | Depends on A01 (direction) **(reviewer-observed)** and relies on SellScore inputs from A01, B01, B02 **(reviewer-observed)** |
| DEC-F01 | Safety Layer Allocation, Caps, Redistribution, and Shortfall | Risk Management | PENDING PRODUCT & RISK SIGN-OFF | YES - Blocker for Allocation | Feeds I01 (shortfall, status); uses `alpha_i` bands, linked to B01 (reviewer-observed); related to G01 (post-allocation filtering causes shortfall) |
| DEC-G01 | Stability Check and Churn Control Ordering | Compliance & Operations | PENDING RISK & COMPLIANCE SIGN-OFF | Moderate (Proposed, not approved: upfront filter) | Linked to I01 and Section 10 eligibility (foundations doc); related to F01; touches C01 clip ordering |
| DEC-H01 | Confidence Score Metric and Scale Consistency | Data Science / ML Team | PENDING QUANT RESEARCH SIGN-OFF | Minor (Proposed, not approved: normalized-factor placeholder) | Interpretation B uses normalized Risk, provisional until J01 (reviewer-observed) |
| DEC-I01 | Output Contract, Action Bands, and Empty Portfolio Semantics | Frontend & API Gateway Lead | PENDING PRODUCT & FRONTEND SIGN-OFF | Moderate (Affects response DTO) | Linked to F01 (shortfall), G01 and Section 10 eligibility (foundations doc); test `test_error_empty_portfolio_scoring` |
| DEC-J01 | Input Convention Standardization (Drawdown, Tax Rate, Horizon) | Data Engineering | PENDING DATA ENGINEERING & FINANCE SIGN-OFF | YES - Blocker for Engine Inputs | Feeds RISK, TAX, OPPORTUNITY_COST factor columns (foundations doc caveat); needed for SellScore (foundations doc) |

Register matrix topic wording, where it differs from the section title: A01 "SellScore Factor Signs"; B01 "Regime Weight Sum (RISK_OFF)"; B02 "Urgency Weight Zero Floor / Residual Return Sensitivity (OC term)"; C01 "Intelligence Layer Interaction"; D01 "Real Estate Option A vs B"; E01 "Single-Asset Formula Consistency"; F01 "Allocation Shortfall & Safety Caps"; G01 "Stability / Churn Ordering"; H01 "Confidence Score Definition"; I01 "Output Schema & HOLD Semantics"; J01 "Upstream Decimal Units".

**Test plan tagging (`Requires Approval`).** The test plan has 11 scenarios tagged `Requires Approval (DEC-xxx)`: `test_weight_config_risk_off_policy` (B01), `test_sell_score_calculation_invariants` (A01), `test_intelligence_urgency_boost` (C01), `test_intelligence_loss_prob_penalty` (C01), `test_intelligence_real_estate_protect_policy` (D01), `test_intelligence_real_estate_big_ticket_policy` (D01), `test_intelligence_regime_risk_off` (C01), `test_intelligence_overlay_bounds_reachable` (C01), `test_regime_risk_off_high_urgency` (B01/B02/C01), `test_regime_risk_off_low_urgency` (B01/C01) and `test_error_empty_portfolio_scoring` (I01). No scenario is tagged for DEC-E01, F01, G01, H01 or J01.

---

## Approval workflow

**This workflow is a proposed process for Finance/Product to confirm. The source documents do not define one.** It contains no policy content.

1. **Review.** The stakeholder reads the decision in the register and in this pack, including the register's options and consequences.
2. **Record.** The stakeholder records exactly one of Approve, Reject or Defer in the decision block, with name, role, date and an evidence reference. For Approve, the stakeholder writes the selected option or approved wording. This pack does not prefill it.
3. **Reason for Reject or Defer.** Any Reject or Defer records a reason and a next action.
4. **Transcribe.** The approved wording is transcribed into the register in a separate PR. The register's own rule applies: only explicit sign-off makes something an approved invariant.
5. **Unblock.** Only after step 4 may tests marked `Requires Approval (DEC-xxx)` be parameterized against the approved decision, and a `PolicyRegistry` entry be supplied for that decision (foundations doc).
6. **Update the log.** The decision log below is updated in the same change as the register.

---

## Questions the source documents do not answer

All items are **reviewer-added** and are not answered in the register, test plan, foundations doc or Phase 1 doc. Decision-specific questions (`RQ-A01-1` and so on) appear in each decision section above.

1. **Signing authority.** The matrix "Primary Stakeholder" and the per-decision "Approval Status" line name different owners for several decisions (for example A01: Head of Quantitative Research versus Finance; B01: Quant Finance Team versus Quant / Finance). Who formally signs for Finance and for Product on each decision?
2. **Deadline and quorum.** No deadline, quorum, or rule for when several named parties must all sign (for example "Product & Desk", "Product & Risk") is stated.
3. **Acceptable evidence.** No document says what evidence artifacts are acceptable for sign-off (a specification reference, a meeting minute, a quant memo, a backtest).
4. **Partial approval.** Some decisions contain several sub-questions (B02, E01, H01, J01). Can part of a decision be approved while the rest is deferred, and how is that recorded?
5. **Specification source.** The register cites a PDF path under `finance/`. This pack did not inspect the PDF. Is the PDF the version reviewers should use, and where is it stored for them?
6. **Section 9 re-normalization scope.** The register states that Section 9 re-normalizes when `TU <= 7` and is silent on `TU > 7`. Beyond the B01 question as asked, is there other specification text that says whether re-normalization applies when `TU > 7`?
7. **Register and Phase 1 wording differences.** Phase 1 section 6 asks for confirmation of values or boundaries that the register questions do not cover (the C01 tunables, the I01 `SellPercentage` bands, the G01 Section 13 ordering) and describes D01 Option A as "default". Which document governs when they differ?
8. **Register maintenance.** Who is allowed to merge a register update after a decision, and does a reviewer outside the code owners need to be involved? (`CODEOWNERS` lists `@aaryaakhandwani` and `@swayamtalreja` for all files.)

---

## Decision log

All 11 decisions are Pending. Approver name, role and date are blank. Fill in this table only through the approval workflow above.

| Decision ID | Topic | Owner per register (matrix) | Decision (Approve / Reject / Defer / Pending) | Approved wording or reference | Approver name and role | Date | Evidence / notes |
|---|---|---|---|---|---|---|---|
| DEC-A01 | SellScore Directionality and Factor Contribution Signs | Head of Quantitative Research | Pending | | | | |
| DEC-B01 | Market Regime Weight Normalization and Sum Discrepancy | Quant Finance Team | Pending | | | | |
| DEC-B02 | Urgency Weight Adjustment Interaction with Regime Weights | Quant Finance Team | Pending | | | | |
| DEC-C01 | Intelligence Layer Context Adjustments and Thresholds | Product Lead | Pending | | | | |
| DEC-D01 | Real Estate Liquidation Strategy (Option A vs. Option B) | Wealth Product Lead | Pending | | | | |
| DEC-E01 | Single-Asset Optimization Formula and Override Comparability | Quant Finance Team | Pending | | | | |
| DEC-F01 | Safety Layer Allocation, Caps, Redistribution, and Shortfall | Risk Management | Pending | | | | |
| DEC-G01 | Stability Check and Churn Control Ordering | Compliance & Operations | Pending | | | | |
| DEC-H01 | Confidence Score Metric and Scale Consistency | Data Science / ML Team | Pending | | | | |
| DEC-I01 | Output Contract, Action Bands, and Empty Portfolio Semantics | Frontend & API Gateway Lead | Pending | | | | |
| DEC-J01 | Input Convention Standardization (Drawdown, Tax Rate, Horizon) | Data Engineering | Pending | | | | |
