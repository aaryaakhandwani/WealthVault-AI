"""End-to-end Smart Liquidation Engine orchestrator and output contracts (Spec Sec 10-22)."""

from enum import Enum
import math
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

from src.liquidation.allocation import (
    ScoredCandidate,
    allocate_liquidation,
    evaluate_eligibility_and_churn,
    evaluate_rebalance_triggers,
)
from src.liquidation.enums import AssetClass, MarketState
from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.explainability import build_asset_explanation
from src.liquidation.factors import FactorName, prepare_factors
from src.liquidation.policies import (
    ChurnStabilityPolicy,
    ConfidenceScorePolicy,
    InputConventionPolicy,
    IntelligenceOverlayPolicy,
    OutputContractPolicy,
    RealEstateStrategyPolicy,
    SafetyAllocationPolicy,
    SellScoreFormulaPolicy,
    SingleAssetOverridePolicy,
    UrgencyWeightPolicy,
    WeightNormalizationPolicy,
)
from src.liquidation.policy import DecisionId, PolicyRegistry
from src.liquidation.schemas import LiquidationRequest
from src.liquidation.scoring import (
    IntelligenceAdjustment,
    compute_base_sell_score,
    compute_confidence_score,
    compute_intelligence_overlay,
    compute_score_bounds,
    diagnose_alpha_calibration,
    evaluate_sell_fraction,
    resolve_market_weights,
)
from src.liquidation.scoring_utils import check_contribution_reconciliation


class LiquidationAction(str, Enum):
    """Per-asset action classification (Spec Section 21 / DEC-I01)."""

    SELL = "SELL"
    PARTIAL = "PARTIAL"
    HOLD = "HOLD"


class LiquidationPlanStatus(str, Enum):
    """Overall liquidation plan outcome status (DEC-F01 / DEC-I01)."""

    EXECUTED = "EXECUTED"
    PARTIAL_SHORTFALL = "PARTIAL_SHORTFALL"
    HOLD = "HOLD"


class ShortfallWarning(BaseModel):
    """Structured shortfall metadata when safety limits prevent raising full target R."""

    model_config = ConfigDict(frozen=True)

    requested_amount: float = Field(..., ge=0.0)
    allocated_amount: float = Field(..., ge=0.0)
    shortfall_amount: float = Field(..., ge=0.0)
    message: str


class AssetScoreResult(BaseModel):
    """Detailed per-asset scoring and attribution record for auditability."""

    model_config = ConfigDict(frozen=True)

    asset_id: str
    asset_class: AssetClass
    base_sell_score: float
    intelligence_delta: float
    adj_sell_score: float
    confidence: float = Field(..., ge=0.0, le=1.0)
    is_stable: bool
    alpha_fraction: float = Field(..., ge=0.0, le=1.0)
    contributions: dict[str, float]


class AssetAllocation(BaseModel):
    """Executable sell allocation row (SellAmount_i > 0, Spec Section 21)."""

    model_config = ConfigDict(frozen=True)

    asset_id: str
    asset_class: AssetClass
    sell_amount: float = Field(..., gt=0.0)
    sell_percentage: float = Field(..., gt=0.0, le=1.0)
    action: LiquidationAction
    adj_sell_score: float
    confidence: float = Field(..., ge=0.0, le=1.0)
    reason: str


class HoldAllocation(BaseModel):
    """Non-sold holding row (SellAmount_i == 0, DEC-I01 summary/hold view)."""

    model_config = ConfigDict(frozen=True)

    asset_id: str
    asset_class: AssetClass
    sell_amount: float = Field(default=0.0, ge=0.0)
    sell_percentage: float = Field(default=0.0, ge=0.0)
    action: LiquidationAction = LiquidationAction.HOLD
    adj_sell_score: Optional[float] = None
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    reason: str


class LiquidationPlan(BaseModel):
    """Complete Phase 2 Smart Liquidation Engine response contract (DEC-I01)."""

    model_config = ConfigDict(frozen=True)

    status: LiquidationPlanStatus
    market_state: MarketState
    requested_amount: float = Field(..., ge=0.0)
    effective_target_amount: float = Field(..., ge=0.0)
    total_liquidated: float = Field(..., ge=0.0)
    shortfall: float = Field(..., ge=0.0)
    shortfall_warning: Optional[ShortfallWarning] = None
    single_asset_override_applied: bool = False
    override_asset_id: Optional[str] = None
    applied_weights: dict[str, float] = Field(default_factory=dict)
    rebalance_triggered_assets: tuple[str, ...] = ()
    rebalance_triggered_classes: tuple[AssetClass, ...] = ()
    safety_warnings: tuple[str, ...] = ()
    calibration_warnings: tuple[str, ...] = ()
    allocations: tuple[AssetAllocation, ...] = ()
    holds: tuple[HoldAllocation, ...] = ()
    scores: tuple[AssetScoreResult, ...] = ()


class SmartLiquidationEngine:
    """Orchestrates Phase 2 Smart Liquidation scoring, allocation, safety, and explanation.

    Requires an explicit :class:`PolicyRegistry` containing all 11 decisions
    (``DEC-A01`` through ``DEC-J01``); calling with an unconfigured registry raises
    :class:`PolicyNotConfiguredError`.
    """

    def __init__(self, registry: PolicyRegistry) -> None:
        if not isinstance(registry, PolicyRegistry):
            raise LiquidationValidationError("registry must be a PolicyRegistry instance.")
        self._registry = registry
        self._formula_policy: SellScoreFormulaPolicy = registry.require(
            DecisionId.DEC_A01, SellScoreFormulaPolicy
        )
        self._weight_norm_policy: WeightNormalizationPolicy = registry.require(
            DecisionId.DEC_B01, WeightNormalizationPolicy
        )
        self._urgency_policy: UrgencyWeightPolicy = registry.require(
            DecisionId.DEC_B02, UrgencyWeightPolicy
        )
        self._overlay_policy: IntelligenceOverlayPolicy = registry.require(
            DecisionId.DEC_C01, IntelligenceOverlayPolicy
        )
        self._real_estate_policy: RealEstateStrategyPolicy = registry.require(
            DecisionId.DEC_D01, RealEstateStrategyPolicy
        )
        self._override_policy: SingleAssetOverridePolicy = registry.require(
            DecisionId.DEC_E01, SingleAssetOverridePolicy
        )
        self._safety_policy: SafetyAllocationPolicy = registry.require(
            DecisionId.DEC_F01, SafetyAllocationPolicy
        )
        self._churn_policy: ChurnStabilityPolicy = registry.require(
            DecisionId.DEC_G01, ChurnStabilityPolicy
        )
        self._confidence_policy: ConfidenceScorePolicy = registry.require(
            DecisionId.DEC_H01, ConfidenceScorePolicy
        )
        self._output_policy: OutputContractPolicy = registry.require(
            DecisionId.DEC_I01, OutputContractPolicy
        )
        self._input_policy: InputConventionPolicy = registry.require(
            DecisionId.DEC_J01, InputConventionPolicy
        )

    def _validate_dec_j01_inputs(self, request: LiquidationRequest) -> None:
        if self._input_policy.enforce_unit_interval_rebalance_cutoff and request.rebalance:
            thresh = request.rebalance.rebalance_threshold
            if thresh is not None and (thresh < 0.0 or thresh > 1.0):
                raise LiquidationValidationError(
                    "DEC-J01 requires rebalance_threshold in [0.0, 1.0]."
                )
        for asset in request.assets:
            if (
                self._input_policy.enforce_unit_interval_drawdown
                and asset.max_drawdown is not None
                and (asset.max_drawdown < 0.0 or asset.max_drawdown > 1.0)
            ):
                raise LiquidationValidationError(
                    f"DEC-J01 requires max_drawdown in [0.0, 1.0] for {asset.asset_id}."
                )
            if (
                self._input_policy.enforce_unit_interval_tax_rate
                and asset.tax_rate is not None
                and (asset.tax_rate < 0.0 or asset.tax_rate > 1.0)
            ):
                raise LiquidationValidationError(
                    f"DEC-J01 requires tax_rate in [0.0, 1.0] for {asset.asset_id}."
                )

    def evaluate(self, request: LiquidationRequest) -> LiquidationPlan:
        """Execute the full Phase 2 Smart Liquidation pipeline for ``request``."""
        if not isinstance(request, LiquidationRequest):
            raise LiquidationValidationError("request must be a LiquidationRequest instance.")
        self._validate_dec_j01_inputs(request)

        weights = resolve_market_weights(
            request.market_state,
            request.urgency_days,
            self._weight_norm_policy,
            self._urgency_policy,
        )
        applied_weights_dict = {
            name.value: weights[name] for name in FactorName
        }
        bounds = compute_score_bounds(
            weights,
            self._formula_policy,
            request.market_state,
            request.urgency_days,
            self._overlay_policy,
            self._real_estate_policy,
        )
        calibration_diag = diagnose_alpha_calibration(
            self._safety_policy.alpha_bands,
            bounds,
            request.market_state,
            request.urgency_days,
        )

        total_portfolio = math.fsum(a.current_value for a in request.assets)
        rebalance_eval = evaluate_rebalance_triggers(request, total_portfolio)
        effective_target = request.required_amount
        is_rebalance_only = False
        if (
            request.required_amount <= 0.0
            and rebalance_eval.total_overweight_excess > 1e-9
        ):
            effective_target = rebalance_eval.total_overweight_excess
            is_rebalance_only = True

        eligibility = evaluate_eligibility_and_churn(
            request.assets, self._churn_policy
        )
        eligible_assets = eligibility.eligible_assets

        if not request.assets or not eligible_assets:
            holds: tuple[HoldAllocation, ...] = ()
            if self._output_policy.include_hold_holdings:
                holds = tuple(
                    HoldAllocation(
                        asset_id=asset.asset_id,
                        asset_class=asset.asset_class,
                        reason=eligibility.ineligible_reasons.get(
                            asset.asset_id, "No eligible assets to liquidate"
                        ),
                    )
                    for asset in request.assets
                )
            shortfall = effective_target if effective_target > 1e-9 else 0.0
            warning = (
                ShortfallWarning(
                    requested_amount=effective_target,
                    allocated_amount=0.0,
                    shortfall_amount=shortfall,
                    message="No eligible assets available to meet requested liquidation.",
                )
                if shortfall > 0.0
                else None
            )
            return LiquidationPlan(
                status=LiquidationPlanStatus.HOLD,
                market_state=request.market_state,
                requested_amount=request.required_amount,
                effective_target_amount=effective_target,
                total_liquidated=0.0,
                shortfall=shortfall,
                shortfall_warning=warning,
                applied_weights=applied_weights_dict,
                rebalance_triggered_assets=rebalance_eval.triggered_assets,
                rebalance_triggered_classes=rebalance_eval.triggered_classes,
                calibration_warnings=calibration_diag.warnings,
                holds=holds,
            )

        factor_table = prepare_factors(eligible_assets)
        scored_candidates: list[ScoredCandidate] = []
        intelligence_by_id: dict[str, IntelligenceAdjustment] = {}
        contribs_by_id: dict[str, dict[FactorName, float]] = {}
        score_results: list[AssetScoreResult] = []

        for asset in eligible_assets:
            aid = asset.asset_id
            af = factor_table.get(aid)
            base_score, contributions = compute_base_sell_score(
                af, weights, self._formula_policy
            )
            intelligence = compute_intelligence_overlay(
                asset,
                af,
                request.market_state,
                request.urgency_days,
                self._overlay_policy,
                self._real_estate_policy,
            )
            adj_score = base_score + intelligence.clipped_delta
            adj_score = 0.0 if adj_score == 0.0 else adj_score
            check_contribution_reconciliation(
                {
                    **{name.value: val for name, val in contributions.items()},
                    "intelligence_delta": intelligence.clipped_delta,
                },
                adj_score,
                tolerance=1e-9,
            )

            is_stable = (
                asset.previous_score is not None
                and abs(adj_score - asset.previous_score)
                < self._churn_policy.min_score_change
            )
            alpha_fraction = evaluate_sell_fraction(
                adj_score, self._safety_policy.alpha_bands
            )
            confidence = compute_confidence_score(af, self._confidence_policy)

            intelligence_by_id[aid] = intelligence
            contribs_by_id[aid] = contributions
            scored_candidates.append(
                ScoredCandidate(
                    asset=asset,
                    adj_sell_score=adj_score,
                    l_norm=af.normalized[FactorName.LIQUIDITY],
                    tax_norm=af.normalized[FactorName.TAX],
                    is_stable=is_stable,
                    alpha_fraction=alpha_fraction,
                )
            )
            score_results.append(
                AssetScoreResult(
                    asset_id=aid,
                    asset_class=asset.asset_class,
                    base_sell_score=base_score,
                    intelligence_delta=intelligence.clipped_delta,
                    adj_sell_score=adj_score,
                    confidence=confidence,
                    is_stable=is_stable,
                    alpha_fraction=alpha_fraction,
                    contributions={name.value: val for name, val in contributions.items()},
                )
            )

        allocation_outcome = allocate_liquidation(
            request.assets,
            scored_candidates,
            effective_target,
            self._safety_policy,
            self._override_policy,
            allow_single_asset_override=not is_rebalance_only,
        )

        score_by_id = {sr.asset_id: sr for sr in score_results}
        candidate_by_id = {c.asset.asset_id: c for c in scored_candidates}

        allocations: list[AssetAllocation] = []
        hold_rows: list[HoldAllocation] = []

        # Order allocations consistently: override first, else execution sort order
        ordered_candidates = sorted(
            scored_candidates,
            key=lambda c: (
                c.is_stable,
                -c.adj_sell_score,
                -c.l_norm,
                c.tax_norm,
                c.asset.asset_id,
            ),
        )

        for c in ordered_candidates:
            aid = c.asset.asset_id
            sell_amt = allocation_outcome.sell_amounts.get(aid, 0.0)
            sr = score_by_id[aid]
            if sell_amt > 1e-9:
                sell_pct = min(1.0, sell_amt / c.asset.current_value)
                action = (
                    LiquidationAction.SELL
                    if sell_pct >= self._output_policy.sell_action_cutoff
                    else LiquidationAction.PARTIAL
                )
                reason = build_asset_explanation(
                    aid,
                    sell_amt,
                    contribs_by_id[aid],
                    intelligence_by_id[aid],
                    min_magnitude=self._output_policy.min_explanation_magnitude,
                    max_drivers=self._output_policy.max_explanation_drivers,
                    is_stable=c.is_stable,
                )
                allocations.append(
                    AssetAllocation(
                        asset_id=aid,
                        asset_class=c.asset.asset_class,
                        sell_amount=sell_amt,
                        sell_percentage=sell_pct,
                        action=action,
                        adj_sell_score=sr.adj_sell_score,
                        confidence=sr.confidence,
                        reason=reason,
                    )
                )
            elif self._output_policy.include_hold_holdings:
                hold_reason = (
                    f"Superseded by single-asset override ({allocation_outcome.override_asset_id})"
                    if allocation_outcome.single_asset_override_applied
                    else (
                        "Zero target liquidation amount"
                        if effective_target <= 1e-9
                        else "Not required or constrained by safety caps"
                    )
                )
                hold_rows.append(
                    HoldAllocation(
                        asset_id=aid,
                        asset_class=c.asset.asset_class,
                        adj_sell_score=sr.adj_sell_score,
                        confidence=sr.confidence,
                        reason=build_asset_explanation(
                            aid,
                            0.0,
                            contribs_by_id[aid],
                            intelligence_by_id[aid],
                            hold_reason=hold_reason,
                        ),
                    )
                )

        if self._output_policy.include_hold_holdings:
            for asset in request.assets:
                if asset.asset_id not in candidate_by_id:
                    hold_rows.append(
                        HoldAllocation(
                            asset_id=asset.asset_id,
                            asset_class=asset.asset_class,
                            reason=build_asset_explanation(
                                asset.asset_id,
                                0.0,
                                {},
                                IntelligenceAdjustment(0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                                hold_reason=eligibility.ineligible_reasons.get(
                                    asset.asset_id, "Ineligible"
                                ),
                            ),
                        )
                    )

        shortfall_warning: Optional[ShortfallWarning] = None
        if allocation_outcome.shortfall > 1e-9:
            status = (
                LiquidationPlanStatus.PARTIAL_SHORTFALL
                if allocation_outcome.total_liquidated > 1e-9
                else LiquidationPlanStatus.HOLD
            )
            shortfall_warning = ShortfallWarning(
                requested_amount=effective_target,
                allocated_amount=allocation_outcome.total_liquidated,
                shortfall_amount=allocation_outcome.shortfall,
                message=(
                    f"Raised {allocation_outcome.total_liquidated:,.2f} of "
                    f"{effective_target:,.2f} target; shortfall of "
                    f"{allocation_outcome.shortfall:,.2f} under strict safety constraints."
                ),
            )
        elif allocation_outcome.total_liquidated <= 1e-9:
            status = LiquidationPlanStatus.HOLD
        else:
            status = LiquidationPlanStatus.EXECUTED

        return LiquidationPlan(
            status=status,
            market_state=request.market_state,
            requested_amount=request.required_amount,
            effective_target_amount=effective_target,
            total_liquidated=allocation_outcome.total_liquidated,
            shortfall=allocation_outcome.shortfall,
            shortfall_warning=shortfall_warning,
            single_asset_override_applied=allocation_outcome.single_asset_override_applied,
            override_asset_id=allocation_outcome.override_asset_id,
            applied_weights=applied_weights_dict,
            rebalance_triggered_assets=rebalance_eval.triggered_assets,
            rebalance_triggered_classes=rebalance_eval.triggered_classes,
            safety_warnings=allocation_outcome.safety_warnings,
            calibration_warnings=calibration_diag.warnings,
            allocations=tuple(allocations),
            holds=tuple(hold_rows),
            scores=tuple(score_results),
        )
