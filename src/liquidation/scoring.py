"""Pure scoring functions for Phase 2 Smart Liquidation Engine (Spec Sections 7-9, 11-12A, 14, 20)."""

from dataclasses import dataclass
import math
from types import MappingProxyType
from typing import Mapping

from src.liquidation.enums import AssetClass, MarketState
from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.factors import AssetFactors, FactorName
from src.liquidation.policies import (
    AlphaBandPolicy,
    ConfidenceScorePolicy,
    IntelligenceOverlayPolicy,
    RealEstateStrategyPolicy,
    SellScoreFormulaPolicy,
    UrgencyWeightPolicy,
    WeightNormalizationPolicy,
)
from src.liquidation.schemas import PortfolioAsset
from src.liquidation.scoring_utils import (
    check_contribution_reconciliation,
    clip_symmetric,
)
from src.liquidation.weights import FactorWeights

_MARKET_WEIGHT_PROFILES: Mapping[MarketState, Mapping[FactorName, float]] = MappingProxyType(
    {
        MarketState.NEUTRAL: MappingProxyType(
            {
                FactorName.LIQUIDITY: 0.25,
                FactorName.RISK: 0.20,
                FactorName.TAX: 0.15,
                FactorName.LOSS_PROBABILITY: 0.15,
                FactorName.OPPORTUNITY_COST: 0.15,
                FactorName.ADJUSTED_RETURN: 0.10,
            }
        ),
        MarketState.RISK_ON: MappingProxyType(
            {
                FactorName.LIQUIDITY: 0.20,
                FactorName.RISK: 0.15,
                FactorName.TAX: 0.15,
                FactorName.LOSS_PROBABILITY: 0.10,
                FactorName.OPPORTUNITY_COST: 0.15,
                FactorName.ADJUSTED_RETURN: 0.25,
            }
        ),
        MarketState.RISK_OFF: MappingProxyType(
            {
                FactorName.LIQUIDITY: 0.30,
                FactorName.RISK: 0.30,
                FactorName.TAX: 0.15,
                FactorName.LOSS_PROBABILITY: 0.20,
                FactorName.OPPORTUNITY_COST: 0.15,
                FactorName.ADJUSTED_RETURN: 0.05,
            }
        ),
    }
)


@dataclass(frozen=True)
class IntelligenceAdjustment:
    """Breakdown of Spec Section 12/12A context overlay and symmetric clipping."""

    urgency_delta: float
    loss_probability_delta: float
    risk_off_delta: float
    real_estate_delta: float
    raw_delta: float
    clipped_delta: float


def resolve_market_weights(
    market_state: MarketState,
    urgency_days: int,
    norm_policy: WeightNormalizationPolicy,
    urgency_policy: UrgencyWeightPolicy,
) -> FactorWeights:
    """Resolve factor weights for ``market_state`` and ``urgency_days`` (Spec Sec 7-9)."""
    if not isinstance(market_state, MarketState):
        raise LiquidationValidationError("market_state must be a MarketState member.")
    if isinstance(urgency_days, bool) or not isinstance(urgency_days, int) or urgency_days < 0:
        raise LiquidationValidationError("urgency_days must be a non-negative integer.")

    weights = dict(_MARKET_WEIGHT_PROFILES[market_state])
    high_urgency = urgency_days <= urgency_policy.urgency_cutoff_days
    if high_urgency:
        weights[FactorName.LIQUIDITY] += urgency_policy.liquidity_boost
        weights[FactorName.ADJUSTED_RETURN] = max(
            urgency_policy.min_return_weight,
            weights[FactorName.ADJUSTED_RETURN] - urgency_policy.return_reduction,
        )

    should_normalize = (
        norm_policy is WeightNormalizationPolicy.UNCONDITIONAL or high_urgency
    )
    if should_normalize:
        total = math.fsum(weights.values())
        weights = {name: val / total for name, val in weights.items()}

    return FactorWeights.from_mapping(weights)


def compute_base_sell_score(
    asset_factors: AssetFactors,
    weights: FactorWeights,
    formula_policy: SellScoreFormulaPolicy,
) -> tuple[float, dict[FactorName, float]]:
    """Compute base SellScore and per-factor signed contributions (Spec Sec 11 & 21A)."""
    contributions: dict[FactorName, float] = {}
    for name in FactorName:
        contrib = (
            formula_policy.factor_signs[name]
            * weights[name]
            * asset_factors.normalized[name]
        )
        contributions[name] = 0.0 if contrib == 0.0 else contrib

    total = math.fsum(contributions.values())
    total = 0.0 if total == 0.0 else total
    check_contribution_reconciliation(
        {name.value: val for name, val in contributions.items()},
        total,
        tolerance=1e-9,
    )
    return total, contributions


def compute_intelligence_overlay(
    asset: PortfolioAsset,
    asset_factors: AssetFactors,
    market_state: MarketState,
    urgency_days: int,
    overlay_policy: IntelligenceOverlayPolicy,
    real_estate_policy: RealEstateStrategyPolicy,
) -> IntelligenceAdjustment:
    """Compute Spec Section 12 context adjustments and Section 12A symmetric clip."""
    l_norm = asset_factors.normalized[FactorName.LIQUIDITY]
    lp_norm = asset_factors.normalized[FactorName.LOSS_PROBABILITY]
    risk_norm = asset_factors.normalized[FactorName.RISK]

    urgency_delta = 0.0
    if (
        overlay_policy.apply_concurrently
        and urgency_days <= overlay_policy.urgency_cutoff_days
    ):
        urgency_delta = overlay_policy.urgency_boost * l_norm

    lp_trigger = False
    if overlay_policy.use_raw_loss_probability:
        lp_trigger = (
            asset.loss_probability is not None
            and asset.loss_probability > overlay_policy.loss_prob_cutoff
        )
    else:
        lp_trigger = lp_norm > overlay_policy.loss_prob_cutoff
    loss_prob_delta = overlay_policy.loss_prob_boost * lp_norm if lp_trigger else 0.0

    risk_off_delta = 0.0
    if overlay_policy.apply_concurrently and market_state is MarketState.RISK_OFF:
        risk_off_delta = overlay_policy.risk_off_boost * risk_norm

    real_estate_delta = 0.0
    if asset.asset_class is AssetClass.REAL_ESTATE:
        if real_estate_policy is RealEstateStrategyPolicy.PROTECT_ILLIQUID:
            real_estate_delta = -overlay_policy.real_estate_modifier * (1.0 - l_norm)
        elif real_estate_policy is RealEstateStrategyPolicy.BIG_TICKET_LIQUIDATION:
            real_estate_delta = overlay_policy.real_estate_modifier * (1.0 - l_norm)

    raw_delta = math.fsum(
        [urgency_delta, loss_prob_delta, risk_off_delta, real_estate_delta]
    )
    raw_delta = 0.0 if raw_delta == 0.0 else raw_delta
    clipped_delta = clip_symmetric(raw_delta, overlay_policy.cap_limit)

    return IntelligenceAdjustment(
        urgency_delta=0.0 if urgency_delta == 0.0 else urgency_delta,
        loss_probability_delta=0.0 if loss_prob_delta == 0.0 else loss_prob_delta,
        risk_off_delta=0.0 if risk_off_delta == 0.0 else risk_off_delta,
        real_estate_delta=0.0 if real_estate_delta == 0.0 else real_estate_delta,
        raw_delta=raw_delta,
        clipped_delta=clipped_delta,
    )


def evaluate_sell_fraction(adj_sell_score: float, alpha_policy: AlphaBandPolicy) -> float:
    """Return dynamic sell fraction ``alpha_i`` from Spec Section 14 bands."""
    if adj_sell_score >= alpha_policy.high_score_cutoff:
        return alpha_policy.high_fraction
    if adj_sell_score >= alpha_policy.mid_score_cutoff:
        return alpha_policy.mid_fraction
    return alpha_policy.low_fraction


def compute_confidence_score(
    asset_factors: AssetFactors,
    confidence_policy: ConfidenceScorePolicy,
) -> float:
    """Compute Spec Section 20 / DEC-H01 confidence score in ``[0.0, 1.0]``."""
    if confidence_policy.use_normalized_factors:
        values = (
            asset_factors.normalized[FactorName.ADJUSTED_RETURN],
            asset_factors.normalized[FactorName.LOSS_PROBABILITY],
            asset_factors.normalized[FactorName.RISK],
        )
    else:
        raw_vals = (
            asset_factors.raw[FactorName.ADJUSTED_RETURN],
            asset_factors.raw[FactorName.LOSS_PROBABILITY],
            asset_factors.raw[FactorName.RISK],
        )
        if any(v is None for v in raw_vals):
            values = (
                asset_factors.normalized[FactorName.ADJUSTED_RETURN],
                asset_factors.normalized[FactorName.LOSS_PROBABILITY],
                asset_factors.normalized[FactorName.RISK],
            )
        else:
            values = (float(raw_vals[0]), float(raw_vals[1]), float(raw_vals[2]))  # type: ignore[arg-type]

    mean = math.fsum(values) / len(values)
    sq_diff = math.fsum((val - mean) ** 2 for val in values)
    divisor = (len(values) - 1) if confidence_policy.sample_variance else len(values)
    variance = sq_diff / divisor
    raw_conf = 1.0 - variance
    clamped = min(1.0, max(0.0, raw_conf))
    return 0.0 if clamped == 0.0 else clamped
