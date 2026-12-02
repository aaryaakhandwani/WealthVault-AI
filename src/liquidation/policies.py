"""Explicit Phase 2 policy types and owner-delegated baseline builder (DEC-A01..DEC-J01).

Defines concrete policy dataclasses and enums for the 11 Phase 2 decisions plus
Section 14 dynamic sell-fraction (alpha_i) bands. ``PolicyRegistry()`` itself
remains default-free; callers must explicitly supply policies or build a
configured registry via :func:`create_phase2_policy_registry`.
"""

from dataclasses import dataclass
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Mapping, Optional

from src.liquidation.exceptions import LiquidationValidationError
from src.liquidation.factors import FactorName
from src.liquidation.policy import DecisionId, PolicyRegistry


def _require_finite_float(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LiquidationValidationError(f"{name} must be a real number.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise LiquidationValidationError(f"{name} must be finite.")
    return 0.0 if numeric == 0.0 else numeric


def _require_non_negative_float(value: float, name: str) -> float:
    numeric = _require_finite_float(value, name)
    if numeric < 0.0:
        raise LiquidationValidationError(f"{name} must be non-negative.")
    return numeric


def _require_unit_float(value: float, name: str) -> float:
    numeric = _require_finite_float(value, name)
    if numeric < 0.0 or numeric > 1.0:
        raise LiquidationValidationError(f"{name} must be in [0.0, 1.0].")
    return numeric


class WeightNormalizationPolicy(str, Enum):
    """DEC-B01: How market-regime weights are normalized across urgency levels."""

    UNCONDITIONAL = "UNCONDITIONAL"
    CONDITIONAL_ON_URGENCY = "CONDITIONAL_ON_URGENCY"


class RealEstateStrategyPolicy(str, Enum):
    """DEC-D01: Intelligence-layer treatment for illiquid real estate holdings."""

    PROTECT_ILLIQUID = "PROTECT_ILLIQUID"
    BIG_TICKET_LIQUIDATION = "BIG_TICKET_LIQUIDATION"
    NEUTRAL = "NEUTRAL"


class ShortfallBehavior(str, Enum):
    """DEC-F01: Behavior when safety constraints prevent raising full required R."""

    STRICT_ADVISORY = "STRICT_ADVISORY"
    AUTO_RELAX_ALPHA = "AUTO_RELAX_ALPHA"


@dataclass(frozen=True)
class SellScoreFormulaPolicy:
    """DEC-A01: Factor contribution signs and score directionality.

    ``factor_signs`` maps each ``FactorName`` to ``+1`` or ``-1``. Under
    Interpretation A (2026-12-02 owner-delegated decision), higher SellScore
    means more attractive to sell, with ``TAX``, ``OPPORTUNITY_COST``, and
    ``ADJUSTED_RETURN`` negative and ``LIQUIDITY``, ``RISK``, and
    ``LOSS_PROBABILITY`` positive.
    """

    factor_signs: Mapping[FactorName, int]
    higher_sell_score_sells: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.higher_sell_score_sells, bool):
            raise LiquidationValidationError("higher_sell_score_sells must be a bool.")
        if not isinstance(self.factor_signs, Mapping):
            raise LiquidationValidationError("factor_signs must be a mapping.")
        expected = set(FactorName)
        keys = set(self.factor_signs.keys())
        if keys != expected:
            raise LiquidationValidationError(
                "factor_signs must define exactly every FactorName member."
            )
        validated: dict[FactorName, int] = {}
        for name in FactorName:
            sign = self.factor_signs[name]
            if isinstance(sign, bool) or sign not in (-1, 1):
                raise LiquidationValidationError(
                    f"Sign for {name.name} must be +1 or -1, got {sign!r}."
                )
            validated[name] = int(sign)
        object.__setattr__(self, "factor_signs", MappingProxyType(validated))

    def __reduce__(self) -> tuple[Any, ...]:
        return (type(self), (dict(self.factor_signs), self.higher_sell_score_sells))

    def __hash__(self) -> int:
        return hash((frozenset(self.factor_signs.items()), self.higher_sell_score_sells))

    @classmethod
    def interpretation_a(cls) -> "SellScoreFormulaPolicy":
        """Owner-delegated Interpretation A: Tax and Opportunity Cost penalize selling."""
        return cls(
            factor_signs={
                FactorName.LIQUIDITY: 1,
                FactorName.RISK: 1,
                FactorName.TAX: -1,
                FactorName.LOSS_PROBABILITY: 1,
                FactorName.OPPORTUNITY_COST: -1,
                FactorName.ADJUSTED_RETURN: -1,
            },
            higher_sell_score_sells=True,
        )

    @classmethod
    def section_11_literal(cls) -> "SellScoreFormulaPolicy":
        """Alternative Section 11 literal signs (positive Tax and Opportunity Cost)."""
        return cls(
            factor_signs={
                FactorName.LIQUIDITY: 1,
                FactorName.RISK: 1,
                FactorName.TAX: 1,
                FactorName.LOSS_PROBABILITY: 1,
                FactorName.OPPORTUNITY_COST: 1,
                FactorName.ADJUSTED_RETURN: -1,
            },
            higher_sell_score_sells=True,
        )


@dataclass(frozen=True)
class UrgencyWeightPolicy:
    """DEC-B02: Urgency weight shift parameters for TU <= urgency_cutoff_days."""

    urgency_cutoff_days: int = 7
    liquidity_boost: float = 0.10
    return_reduction: float = 0.05
    min_return_weight: float = 0.0

    def __post_init__(self) -> None:
        if isinstance(self.urgency_cutoff_days, bool) or not isinstance(
            self.urgency_cutoff_days, int
        ):
            raise LiquidationValidationError("urgency_cutoff_days must be an integer.")
        if self.urgency_cutoff_days < 0:
            raise LiquidationValidationError("urgency_cutoff_days must be >= 0.")
        object.__setattr__(
            self,
            "liquidity_boost",
            _require_non_negative_float(self.liquidity_boost, "liquidity_boost"),
        )
        object.__setattr__(
            self,
            "return_reduction",
            _require_non_negative_float(self.return_reduction, "return_reduction"),
        )
        object.__setattr__(
            self,
            "min_return_weight",
            _require_non_negative_float(self.min_return_weight, "min_return_weight"),
        )


@dataclass(frozen=True)
class IntelligenceOverlayPolicy:
    """DEC-C01: Context overlay modifiers, trigger cutoffs, and symmetric cap."""

    apply_concurrently: bool = True
    urgency_cutoff_days: int = 7
    urgency_boost: float = 0.05
    loss_prob_cutoff: float = 0.60
    use_raw_loss_probability: bool = True
    loss_prob_boost: float = 0.05
    risk_off_boost: float = 0.05
    real_estate_modifier: float = 0.05
    cap_limit: float = 0.15

    def __post_init__(self) -> None:
        if not isinstance(self.apply_concurrently, bool):
            raise LiquidationValidationError("apply_concurrently must be a bool.")
        if not isinstance(self.use_raw_loss_probability, bool):
            raise LiquidationValidationError("use_raw_loss_probability must be a bool.")
        if isinstance(self.urgency_cutoff_days, bool) or not isinstance(
            self.urgency_cutoff_days, int
        ):
            raise LiquidationValidationError("urgency_cutoff_days must be an integer.")
        if self.urgency_cutoff_days < 0:
            raise LiquidationValidationError("urgency_cutoff_days must be >= 0.")
        object.__setattr__(
            self, "urgency_boost", _require_non_negative_float(self.urgency_boost, "urgency_boost")
        )
        object.__setattr__(
            self,
            "loss_prob_cutoff",
            _require_unit_float(self.loss_prob_cutoff, "loss_prob_cutoff"),
        )
        object.__setattr__(
            self,
            "loss_prob_boost",
            _require_non_negative_float(self.loss_prob_boost, "loss_prob_boost"),
        )
        object.__setattr__(
            self,
            "risk_off_boost",
            _require_non_negative_float(self.risk_off_boost, "risk_off_boost"),
        )
        object.__setattr__(
            self,
            "real_estate_modifier",
            _require_non_negative_float(self.real_estate_modifier, "real_estate_modifier"),
        )
        object.__setattr__(
            self, "cap_limit", _require_non_negative_float(self.cap_limit, "cap_limit")
        )


@dataclass(frozen=True)
class AlphaBandPolicy:
    """Spec Section 14 dynamic sell fraction (alpha_i) bands.

    Note: Under DEC-A01 Interpretation A, empirical recalibration of the numeric
    score cutoffs remains an open production calibration item; these Spec v1.0
    thresholds serve as an explicit configurable baseline.
    """

    high_score_cutoff: float = 0.70
    mid_score_cutoff: float = 0.40
    high_fraction: float = 0.70
    mid_fraction: float = 0.40
    low_fraction: float = 0.20

    def __post_init__(self) -> None:
        hi = _require_finite_float(self.high_score_cutoff, "high_score_cutoff")
        mid = _require_finite_float(self.mid_score_cutoff, "mid_score_cutoff")
        if mid > hi:
            raise LiquidationValidationError(
                "mid_score_cutoff must be <= high_score_cutoff."
            )
        hi_frac = _require_unit_float(self.high_fraction, "high_fraction")
        mid_frac = _require_unit_float(self.mid_fraction, "mid_fraction")
        low_frac = _require_unit_float(self.low_fraction, "low_fraction")
        if not (low_frac <= mid_frac <= hi_frac):
            raise LiquidationValidationError(
                "Alpha fractions must be non-decreasing: low_fraction <= mid_fraction <= high_fraction."
            )
        if hi_frac <= 0.0:
            raise LiquidationValidationError("high_fraction must be > 0.0.")
        object.__setattr__(self, "high_score_cutoff", hi)
        object.__setattr__(self, "mid_score_cutoff", mid)
        object.__setattr__(self, "high_fraction", hi_frac)
        object.__setattr__(self, "mid_fraction", mid_frac)
        object.__setattr__(self, "low_fraction", low_frac)


@dataclass(frozen=True)
class SingleAssetOverridePolicy:
    """DEC-E01: Single-asset override configuration aligned with AdjSellScore."""

    enabled: bool = True
    margin_delta: float = 0.05

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise LiquidationValidationError("enabled must be a bool.")
        object.__setattr__(
            self,
            "margin_delta",
            _require_non_negative_float(self.margin_delta, "margin_delta"),
        )


@dataclass(frozen=True)
class SafetyAllocationPolicy:
    """DEC-F01: Safety-layer concentration cap, survival rule, and shortfall handling."""

    class_concentration_cap: float = 0.80
    min_surviving_classes: int = 2
    shortfall_behavior: ShortfallBehavior = ShortfallBehavior.STRICT_ADVISORY
    alpha_bands: AlphaBandPolicy = AlphaBandPolicy()

    def __post_init__(self) -> None:
        cap = _require_unit_float(self.class_concentration_cap, "class_concentration_cap")
        if cap <= 0.0:
            raise LiquidationValidationError("class_concentration_cap must be > 0.")
        if isinstance(self.min_surviving_classes, bool) or not isinstance(
            self.min_surviving_classes, int
        ):
            raise LiquidationValidationError("min_surviving_classes must be an integer.")
        if self.min_surviving_classes < 1:
            raise LiquidationValidationError("min_surviving_classes must be >= 1.")
        if not isinstance(self.shortfall_behavior, ShortfallBehavior):
            raise LiquidationValidationError(
                "shortfall_behavior must be a ShortfallBehavior member."
            )
        if not isinstance(self.alpha_bands, AlphaBandPolicy):
            raise LiquidationValidationError("alpha_bands must be an AlphaBandPolicy instance.")
        object.__setattr__(self, "class_concentration_cap", cap)


@dataclass(frozen=True)
class ChurnStabilityPolicy:
    """DEC-G01: Upfront churn-control eligibility and Section 13 STABLE bucket rules."""

    min_holding_days: float = 14.0
    cooldown_after_sell_days: float = 7.0
    min_score_change: float = 0.10
    filter_churn_upfront: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.filter_churn_upfront, bool):
            raise LiquidationValidationError("filter_churn_upfront must be a bool.")
        object.__setattr__(
            self,
            "min_holding_days",
            _require_non_negative_float(self.min_holding_days, "min_holding_days"),
        )
        object.__setattr__(
            self,
            "cooldown_after_sell_days",
            _require_non_negative_float(
                self.cooldown_after_sell_days, "cooldown_after_sell_days"
            ),
        )
        object.__setattr__(
            self,
            "min_score_change",
            _require_non_negative_float(self.min_score_change, "min_score_change"),
        )


@dataclass(frozen=True)
class ConfidenceScorePolicy:
    """DEC-H01: Baseline dispersion confidence score over normalized factors."""

    use_normalized_factors: bool = True
    sample_variance: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.use_normalized_factors, bool):
            raise LiquidationValidationError("use_normalized_factors must be a bool.")
        if not isinstance(self.sample_variance, bool):
            raise LiquidationValidationError("sample_variance must be a bool.")


@dataclass(frozen=True)
class OutputContractPolicy:
    """DEC-I01: Execution/hold payload contract and SellPercentage action cutoffs."""

    sell_action_cutoff: float = 0.70
    include_hold_holdings: bool = True
    min_explanation_magnitude: float = 0.02
    max_explanation_drivers: int = 3

    def __post_init__(self) -> None:
        if not isinstance(self.include_hold_holdings, bool):
            raise LiquidationValidationError("include_hold_holdings must be a bool.")
        cutoff = _require_unit_float(self.sell_action_cutoff, "sell_action_cutoff")
        if cutoff <= 0.0:
            raise LiquidationValidationError("sell_action_cutoff must be > 0.")
        object.__setattr__(self, "sell_action_cutoff", cutoff)
        object.__setattr__(
            self,
            "min_explanation_magnitude",
            _require_non_negative_float(
                self.min_explanation_magnitude, "min_explanation_magnitude"
            ),
        )
        if isinstance(self.max_explanation_drivers, bool) or not isinstance(
            self.max_explanation_drivers, int
        ):
            raise LiquidationValidationError("max_explanation_drivers must be an integer.")
        if self.max_explanation_drivers < 1:
            raise LiquidationValidationError("max_explanation_drivers must be >= 1.")


@dataclass(frozen=True)
class InputConventionPolicy:
    """DEC-J01: Strict engine-boundary decimal unit and horizon conventions."""

    enforce_unit_interval_drawdown: bool = True
    enforce_unit_interval_tax_rate: bool = True
    enforce_unit_interval_rebalance_cutoff: bool = True
    shared_annualized_horizon: bool = True

    def __post_init__(self) -> None:
        for attr in (
            "enforce_unit_interval_drawdown",
            "enforce_unit_interval_tax_rate",
            "enforce_unit_interval_rebalance_cutoff",
            "shared_annualized_horizon",
        ):
            if not isinstance(getattr(self, attr), bool):
                raise LiquidationValidationError(f"{attr} must be a bool.")


def create_phase2_policy_registry(
    *,
    sell_score_formula: Optional[SellScoreFormulaPolicy] = None,
    weight_normalization: WeightNormalizationPolicy = WeightNormalizationPolicy.UNCONDITIONAL,
    urgency_weights: Optional[UrgencyWeightPolicy] = None,
    intelligence_overlay: Optional[IntelligenceOverlayPolicy] = None,
    real_estate_strategy: RealEstateStrategyPolicy = RealEstateStrategyPolicy.PROTECT_ILLIQUID,
    single_asset_override: Optional[SingleAssetOverridePolicy] = None,
    safety_allocation: Optional[SafetyAllocationPolicy] = None,
    churn_stability: Optional[ChurnStabilityPolicy] = None,
    confidence_score: Optional[ConfidenceScorePolicy] = None,
    output_contract: Optional[OutputContractPolicy] = None,
    input_convention: Optional[InputConventionPolicy] = None,
) -> PolicyRegistry:
    """Build a complete ``PolicyRegistry`` using the 2026-12-02 delegated policy choices.

    Every entry can be overridden explicitly via keyword arguments. Note that
    ``PolicyRegistry()`` itself remains empty and default-free.
    """
    return PolicyRegistry(
        {
            DecisionId.DEC_A01: sell_score_formula or SellScoreFormulaPolicy.interpretation_a(),
            DecisionId.DEC_B01: weight_normalization,
            DecisionId.DEC_B02: urgency_weights or UrgencyWeightPolicy(),
            DecisionId.DEC_C01: intelligence_overlay or IntelligenceOverlayPolicy(),
            DecisionId.DEC_D01: real_estate_strategy,
            DecisionId.DEC_E01: single_asset_override or SingleAssetOverridePolicy(),
            DecisionId.DEC_F01: safety_allocation or SafetyAllocationPolicy(),
            DecisionId.DEC_G01: churn_stability or ChurnStabilityPolicy(),
            DecisionId.DEC_H01: confidence_score or ConfidenceScorePolicy(),
            DecisionId.DEC_I01: output_contract or OutputContractPolicy(),
            DecisionId.DEC_J01: input_convention or InputConventionPolicy(),
        }
    )
