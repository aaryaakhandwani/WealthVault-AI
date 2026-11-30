# Smart Liquidation Engine: Phase 2 Policy-Independent Foundations

This document describes the technical foundations added for Phase 2 that do **not** encode any of the 11 pending business decisions. It does not replace [phase-1.md](phase-1.md). The Phase 2 business decision register is maintained separately and is referenced here by name only.

## What was added

| Module | Purpose |
|---|---|
| `src/liquidation/policy.py` | `DecisionId` (DEC-A01 to DEC-J01), `DECISION_TOPICS` (short titles), and an immutable `PolicyRegistry` with no defaults. |
| `src/liquidation/exceptions.py` | `PolicyNotConfiguredError` (a `PendingDecisionLogicError`) that names the unresolved decision id. |
| `src/liquidation/factors.py` | `FactorName`, `AssetFactors`, `FactorTable`, `prepare_factors`. Derives the six Spec Section 5/6 features and min-max normalizes each across the supplied assets, keeping raw values alongside. |
| `src/liquidation/weights.py` | `FactorWeights`, a validated container with one weight per `FactorName`. |
| `src/liquidation/scoring_utils.py` | `clip_symmetric(value, limit)` and `check_contribution_reconciliation(contributions, total, *, tolerance)`. |

`prepare_factors` uses only the existing Phase 1 `compute_derived_metrics` and `min_max_normalize`. It applies no signs, weights, thresholds, or unit conversions. The caller decides which assets form the normalization set. An empty input returns an empty table; what an empty portfolio should produce is part of DEC-I01 and is not decided here.

`FactorWeights` rejects missing or extra factors, non-real, boolean, non-finite and negative values, and a zero or non-finite total. It supplies no default weights, no regime tables, no sum-to-one requirement, and no rescaling. Validation runs on every construction path, including the direct constructor. The non-negative rule is a technical convention that assumes factor signs are applied elsewhere (DEC-A01); it must be revisited if that decision encodes sign in the weights.

**DEC-J01 caveat.** The raw and normalized RISK, TAX and OPPORTUNITY_COST columns in a `FactorTable` are provisional. They carry the unresolved drawdown sign, tax-rate unit and horizon unit conventions through unchanged from Phase 1. When DEC-J01 is decided these columns can change meaning, and the min-max result is recomputed from a different composite rather than inverted or rescaled.

**Copy, pickle, equality and hashing.** `FactorWeights`, `AssetFactors`, `FactorTable` and `PolicyRegistry` support `copy.copy`, `copy.deepcopy` and `pickle`. `FactorWeights`, `AssetFactors` and `PolicyRegistry` are rebuilt through their constructors, so reconstructed objects are validated again and stay immutable. `FactorTable` has no custom reduction and no validation of its own. It holds a tuple of `AssetFactors` rows, and those rows are rebuilt through their constructor when the table is copied or pickled, so each row is validated again but the table itself is restored by default dataclass state handling. Equality is by value. `FactorWeights`, `AssetFactors` and `FactorTable` hash from their contents, so equal objects hash equally and can be used in sets and as dict keys. `PolicyRegistry` also hashes from its contents, so `hash()` raises `TypeError` if a supplied policy object is unhashable; the registry itself never mutates. Pickling a `PolicyRegistry` needs picklable policy objects. Pickle is for in-process or trusted use only, because unpickling runs code.

`clip_symmetric` and `check_contribution_reconciliation` have no default `limit` or `tolerance`. Callers must pass them.

## Rule for unresolved policy

Any Phase 2 component that needs a policy from a pending decision must obtain it from a `PolicyRegistry` via `require(DecisionId.DEC_xxx)`. If the caller did not supply it, `PolicyNotConfiguredError` is raised. The message names the decision id and states that no default is assumed. An empty registry reports all 11 decisions as unresolved.

No concrete policy classes or enums are defined, because their shapes would embed proposals that have not been approved.

## Decision status

All 11 decisions remain **PENDING**. Nothing in this change resolves, defaults, or infers any of them.

| Decision | Topic | Status | Blocked future component |
|---|---|---|---|
| DEC-A01 | SellScore directionality and factor signs | PENDING | SellScore formula, factor contributions |
| DEC-B01 | Regime weight normalization | PENDING | Regime weight tables and normalization |
| DEC-B02 | Urgency weight adjustment | PENDING | Urgency-adjusted weights |
| DEC-C01 | Intelligence layer overlays and thresholds | PENDING | Intelligence layer adjustments |
| DEC-D01 | Real estate strategy | PENDING | Real estate handling |
| DEC-E01 | Single-asset optimization and override | PENDING | Single-asset score and override check |
| DEC-F01 | Safety layer caps, redistribution and shortfall | PENDING | Allocation safety constraints and shortfall fallback |
| DEC-G01 | Stability check and churn control ordering | PENDING | Stability and churn control; eligibility filtering |
| DEC-H01 | Confidence score | PENDING | Confidence computation |
| DEC-I01 | Output contract, action bands and empty portfolio | PENDING | Final decision and explanation output |
| DEC-J01 | Input conventions for drawdown, tax rate, horizon | PENDING | Unit and sign conversions of inputs |

## Intentionally not implemented

- **Domain Protocols (for example a SellScore formula strategy).** Their signatures would embed unapproved proposals (inputs, signs, return shape).
- **Eligibility filtering.** Spec Section 10 interacts with DEC-G01 and DEC-I01, so it is deferred.
- **Default weights, regime tables, caps, thresholds, and churn constants.** These are policy values and must come from approved decisions.
- **Unit or sign conversion** of drawdown, tax rate, or horizon (DEC-J01).

## Smallest next step

Obtain Finance and Product sign-off on DEC-A01 (factor signs) and DEC-B01 (weight normalization). These are the first two inputs the SellScore formula needs, but they are not sufficient on their own. Urgency-adjusted weights also need DEC-B02, and RISK, TAX and OPPORTUNITY_COST are only valid scoring inputs once DEC-J01 fixes the drawdown, tax-rate and horizon conventions. DEC-A01 and DEC-B01 are the suggested starting point because they define the formula's shape; the SellScore component can be built on top of `prepare_factors` and `FactorWeights` only after all four are resolved.
