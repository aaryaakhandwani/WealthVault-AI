"""WealthVault-AI Recommendations Engine: Gold Quantitative Decision Engine v1.0."""

from src.recommendations.enums import (
    GoldRecommendationAction,
    MacdSignal,
    MacroRiskRegime,
    RealRateRegime,
    RsiSignal,
    TrendDirection,
)
from src.recommendations.exceptions import RecommendationError, RecommendationValidationError
from src.recommendations.gold import evaluate_gold_recommendation
from src.recommendations.schemas import (
    GoldBlockBreakdown,
    GoldDecisionRequest,
    GoldDecisionResponse,
    GoldForwardInput,
    GoldMacroInput,
    GoldModelQualityInput,
    GoldRiskInput,
    GoldTechnicalInput,
    GoldWeightConfig,
    RecommendationIssue,
    SubScoreOutput,
)

__all__ = [
    "GoldBlockBreakdown",
    "GoldDecisionRequest",
    "GoldDecisionResponse",
    "GoldForwardInput",
    "GoldMacroInput",
    "GoldModelQualityInput",
    "GoldRecommendationAction",
    "GoldRiskInput",
    "GoldTechnicalInput",
    "GoldWeightConfig",
    "MacdSignal",
    "MacroRiskRegime",
    "RealRateRegime",
    "RecommendationError",
    "RecommendationIssue",
    "RecommendationValidationError",
    "RsiSignal",
    "SubScoreOutput",
    "TrendDirection",
    "evaluate_gold_recommendation",
]
