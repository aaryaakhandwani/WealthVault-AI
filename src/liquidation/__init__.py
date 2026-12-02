"""Smart Liquidation Engine — Phase 1 & Phase 2 Implementation.

Exposes validated input schemas, enumerations, pure derived-variable calculations,
min-max normalization utilities, policy-independent foundations, explicit Phase 2
policy types, and the end-to-end SmartLiquidationEngine orchestrator.
"""

from src.liquidation.allocation import (
    AllocationOutcome,
    EligibilityResult,
    RebalanceEvaluation,
    ScoredCandidate,
    allocate_liquidation,
    evaluate_eligibility_and_churn,
    evaluate_rebalance_triggers,
)
from src.liquidation.calculations import (
    DerivedAssetMetrics,
    calculate_adjusted_return,
    calculate_gain,
    calculate_opportunity_cost,
    calculate_risk,
    calculate_tax,
    compute_derived_metrics,
)
from src.liquidation.engine import (
    AssetAllocation,
    AssetScoreResult,
    HoldAllocation,
    LiquidationAction,
    LiquidationPlan,
    LiquidationPlanStatus,
    ShortfallWarning,
    SmartLiquidationEngine,
)
from src.liquidation.enums import AssetClass, AssetType, MarketState
from src.liquidation.exceptions import (
    LiquidationError,
    LiquidationValidationError,
    NoEligibleAssetsError,
    NormalizationError,
    PendingDecisionLogicError,
    PolicyNotConfiguredError,
)
from src.liquidation.explainability import (
    build_asset_explanation,
    select_top_contributors,
)
from src.liquidation.factors import (
    AssetFactors,
    FactorName,
    FactorTable,
    prepare_factors,
)
from src.liquidation.normalization import (
    NEUTRAL_NORMALIZED_VALUE,
    min_max_normalize,
    min_max_normalize_mapping,
)
from src.liquidation.policies import (
    AlphaBandPolicy,
    ChurnStabilityPolicy,
    ConfidenceScorePolicy,
    InputConventionPolicy,
    IntelligenceOverlayPolicy,
    OutputContractPolicy,
    RealEstateStrategyPolicy,
    SafetyAllocationPolicy,
    SellScoreFormulaPolicy,
    ShortfallBehavior,
    SingleAssetOverridePolicy,
    UrgencyWeightPolicy,
    WeightNormalizationPolicy,
    create_phase2_policy_registry,
)
from src.liquidation.policy import DECISION_TOPICS, DecisionId, PolicyRegistry
from src.liquidation.schemas import (
    LiquidationRequest,
    PortfolioAsset,
    RebalanceInfo,
)
from src.liquidation.scoring import (
    AlphaCalibrationDiagnostics,
    IntelligenceAdjustment,
    ScoreRangeBounds,
    compute_base_sell_score,
    compute_confidence_score,
    compute_intelligence_overlay,
    compute_score_bounds,
    diagnose_alpha_calibration,
    evaluate_sell_fraction,
    resolve_market_weights,
)
from src.liquidation.scoring_utils import (
    check_contribution_reconciliation,
    clip_symmetric,
)
from src.liquidation.weights import FactorWeights

__all__ = [
    "AllocationOutcome",
    "AlphaBandPolicy",
    "AlphaCalibrationDiagnostics",
    "AssetAllocation",
    "AssetClass",
    "AssetFactors",
    "AssetScoreResult",
    "AssetType",
    "ChurnStabilityPolicy",
    "ConfidenceScorePolicy",
    "DECISION_TOPICS",
    "DecisionId",
    "DerivedAssetMetrics",
    "EligibilityResult",
    "FactorName",
    "FactorTable",
    "FactorWeights",
    "HoldAllocation",
    "InputConventionPolicy",
    "IntelligenceAdjustment",
    "IntelligenceOverlayPolicy",
    "LiquidationAction",
    "LiquidationError",
    "LiquidationPlan",
    "LiquidationPlanStatus",
    "LiquidationRequest",
    "LiquidationValidationError",
    "MarketState",
    "NEUTRAL_NORMALIZED_VALUE",
    "NoEligibleAssetsError",
    "NormalizationError",
    "OutputContractPolicy",
    "PendingDecisionLogicError",
    "PolicyNotConfiguredError",
    "PolicyRegistry",
    "PortfolioAsset",
    "RealEstateStrategyPolicy",
    "RebalanceEvaluation",
    "RebalanceInfo",
    "SafetyAllocationPolicy",
    "ScoreRangeBounds",
    "ScoredCandidate",
    "SellScoreFormulaPolicy",
    "ShortfallBehavior",
    "ShortfallWarning",
    "SingleAssetOverridePolicy",
    "SmartLiquidationEngine",
    "UrgencyWeightPolicy",
    "WeightNormalizationPolicy",
    "allocate_liquidation",
    "build_asset_explanation",
    "calculate_adjusted_return",
    "calculate_gain",
    "calculate_opportunity_cost",
    "calculate_risk",
    "calculate_tax",
    "check_contribution_reconciliation",
    "clip_symmetric",
    "compute_base_sell_score",
    "compute_confidence_score",
    "compute_derived_metrics",
    "compute_intelligence_overlay",
    "compute_score_bounds",
    "create_phase2_policy_registry",
    "diagnose_alpha_calibration",
    "evaluate_eligibility_and_churn",
    "evaluate_rebalance_triggers",
    "evaluate_sell_fraction",
    "min_max_normalize",
    "min_max_normalize_mapping",
    "prepare_factors",
    "resolve_market_weights",
    "select_top_contributors",
]
