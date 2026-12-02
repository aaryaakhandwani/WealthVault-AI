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


@dataclass(frozen=True)
class ScoreRangeBounds:
    """Exact theoretical bounds of BaseSellScore and AdjSellScore for a regime."""

    min_base_score: float
    max_base_score: float
    min_adj_score: float
    max_adj_score: float
    neutral_midpoint_score: float


@dataclass(frozen=True)
class AlphaCalibrationDiagnostics:
    """Diagnostic summary checking whether AlphaBandPolicy tiers are reachable."""

    bounds: ScoreRangeBounds
    high_tier_reachable_from_base: bool
    high_tier_reachable_with_overlay: bool
    mid_tier_reachable_from_base: bool
    mid_tier_reachable_with_overlay: bool
    warnings: tuple[str, ...]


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


def compute_score_bounds(
    weights: FactorWeights,
    formula_policy: SellScoreFormulaPolicy,
    market_state: MarketState,
    urgency_days: int,
    overlay_policy: IntelligenceOverlayPolicy,
    real_estate_policy: RealEstateStrategyPolicy,
) -> ScoreRangeBounds:
    """Compute exact min/max theoretical BaseSellScore and AdjSellScore bounds."""
    signed_weights = {
        name: formula_policy.factor_signs[name] * weights[name]
        for name in FactorName
    }
    min_base = math.fsum(min(0.0, sw) for sw in signed_weights.values())
    max_base = math.fsum(max(0.0, sw) for sw in signed_weights.values())
    neutral_mid = 0.5 * math.fsum(signed_weights.values())

    urgent = overlay_policy.apply_concurrently and urgency_days <= overlay_policy.urgency_cutoff_days
    risk_off = overlay_policy.apply_concurrently and market_state is MarketState.RISK_OFF

    base_independent_max = math.fsum(
        max(0.0, signed_weights[name])
        for name in (FactorName.TAX, FactorName.OPPORTUNITY_COST, FactorName.ADJUSTED_RETURN)
    )
    base_independent_min = math.fsum(
        min(0.0, signed_weights[name])
        for name in (FactorName.TAX, FactorName.OPPORTUNITY_COST, FactorName.ADJUSTED_RETURN)
    )

    adj_max_candidates: list[float] = []
    adj_min_candidates: list[float] = []

    for l_norm in (0.0, 1.0):
        for r_norm in (0.0, 1.0):
            for lp_norm, lp_trig in ((0.0, False), (1.0, False), (1.0, True)):
                for is_re in (False, True):
                    base_part = (
                        signed_weights[FactorName.LIQUIDITY] * l_norm
                        + signed_weights[FactorName.RISK] * r_norm
                        + signed_weights[FactorName.LOSS_PROBABILITY] * lp_norm
                    )
                    urg_delta = overlay_policy.urgency_boost * l_norm if urgent else 0.0
                    lp_delta = overlay_policy.loss_prob_boost * lp_norm if lp_trig else 0.0
                    ro_delta = overlay_policy.risk_off_boost * r_norm if risk_off else 0.0
                    re_delta = 0.0
                    if is_re:
                        if real_estate_policy is RealEstateStrategyPolicy.PROTECT_ILLIQUID:
                            re_delta = -overlay_policy.real_estate_modifier * (1.0 - l_norm)
                        elif real_estate_policy is RealEstateStrategyPolicy.BIG_TICKET_LIQUIDATION:
                            re_delta = overlay_policy.real_estate_modifier * (1.0 - l_norm)
                    clipped = clip_symmetric(
                        math.fsum([urg_delta, lp_delta, ro_delta, re_delta]),
                        overlay_policy.cap_limit,
                    )
                    adj_max_candidates.append(base_independent_max + base_part + clipped)
                    adj_min_candidates.append(base_independent_min + base_part + clipped)

    return ScoreRangeBounds(
        min_base_score=0.0 if min_base == 0.0 else min_base,
        max_base_score=0.0 if max_base == 0.0 else max_base,
        min_adj_score=min(adj_min_candidates),
        max_adj_score=max(adj_max_candidates),
        neutral_midpoint_score=0.0 if neutral_mid == 0.0 else neutral_mid,
    )


def diagnose_alpha_calibration(
    alpha_policy: AlphaBandPolicy,
    bounds: ScoreRangeBounds,
    market_state: MarketState,
    urgency_days: int,
) -> AlphaCalibrationDiagnostics:
    """Check whether AlphaBandPolicy tiers are mathematically reachable under ``bounds``."""
    eps = 1e-12
    high_base = bounds.max_base_score + eps >= alpha_policy.high_score_cutoff
    high_adj = bounds.max_adj_score + eps >= alpha_policy.high_score_cutoff
    mid_base = bounds.max_base_score + eps >= alpha_policy.mid_score_cutoff
    mid_adj = bounds.max_adj_score + eps >= alpha_policy.mid_score_cutoff

    warnings: list[str] = []
    if not high_adj:
        warnings.append(
            f"AlphaBandPolicy high tier (>= {alpha_policy.high_score_cutoff:.2f} -> "
            f"alpha={alpha_policy.high_fraction:.2f}) is unreachable under "
            f"{market_state.value} (TU={urgency_days}d): max AdjSellScore is "
            f"{bounds.max_adj_score:.4f}; engine falls back conservatively to <= "
            f"{alpha_policy.mid_fraction:.2f}."
        )
    elif not high_base:
        warnings.append(
            f"AlphaBandPolicy high tier (>= {alpha_policy.high_score_cutoff:.2f}) is "
            f"unreachable from BaseSellScore alone (max {bounds.max_base_score:.4f}) under "
            f"{market_state.value} (TU={urgency_days}d) and requires positive intelligence overlay."
        )
    if not mid_adj:
        warnings.append(
            f"AlphaBandPolicy mid tier (>= {alpha_policy.mid_score_cutoff:.2f}) is "
            f"unreachable under {market_state.value} (TU={urgency_days}d): max AdjSellScore is "
            f"{bounds.max_adj_score:.4f}; all assets use low_fraction={alpha_policy.low_fraction:.2f}."
        )

    return AlphaCalibrationDiagnostics(
        bounds=bounds,
        high_tier_reachable_from_base=high_base,
        high_tier_reachable_with_overlay=high_adj,
        mid_tier_reachable_from_base=mid_base,
        mid_tier_reachable_with_overlay=mid_adj,
        warnings=tuple(warnings),
    )
