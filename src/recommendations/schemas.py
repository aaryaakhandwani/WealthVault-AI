"""Pydantic v2 contracts for Gold Quantitative Decision Engine (`DecisionScoreGold`)."""

from __future__ import annotations

import math
from datetime import date
from typing import Annotated, Any, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from src.financial.enums import ValidityStatus
from src.recommendations.enums import (
    GoldRecommendationAction,
    MacroRiskRegime,
    MacdSignal,
    RealRateRegime,
    RsiSignal,
    TrendDirection,
)


def _validate_optional_finite_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a finite numeric value or None, got {type(value).__name__}.")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"Numeric value must be finite, got {value!r}.")
    return 0.0 if numeric == 0.0 else numeric


def _validate_required_finite_float(value: Any) -> float:
    checked = _validate_optional_finite_float(value)
    if checked is None:
        raise ValueError("Numeric value cannot be None.")
    return checked


OptionalFiniteFloat = Annotated[
    Optional[float],
    BeforeValidator(_validate_optional_finite_float),
]
FiniteFloat = Annotated[
    float,
    BeforeValidator(_validate_required_finite_float),
]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GoldForwardInput(_StrictModel):
    """Block 1 forward forecast inputs (§2.1, §3)."""

    expected_change_pct: OptionalFiniteFloat = None
    current_price: OptionalFiniteFloat = Field(default=None, gt=0.0)
    predicted_price_30d: OptionalFiniteFloat = Field(default=None, gt=0.0)


class GoldRiskInput(_StrictModel):
    """Block 2 risk & hedging inputs (§2.1, §2.2, §4)."""

    volatility_score: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    gold_close_prices_1y: Optional[list[FiniteFloat]] = Field(default=None, max_length=5000)
    max_drawdown_1y: OptionalFiniteFloat = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description="Non-negative 1Y max drawdown magnitude in [0, 1] per DEC-J01.",
    )
    gold_daily_returns_3y: Optional[list[FiniteFloat]] = Field(default=None, max_length=5000)
    equity_daily_returns_3y: Optional[list[FiniteFloat]] = Field(default=None, max_length=5000)
    tail_corr_gold_equity: OptionalFiniteFloat = Field(default=None, ge=-1.0, le=1.0)

    @model_validator(mode="after")
    def validate_series(self) -> "GoldRiskInput":
        if self.gold_close_prices_1y is not None:
            if any(p <= 0.0 for p in self.gold_close_prices_1y):
                raise ValueError("gold_close_prices_1y values must all be > 0.")
        for label, seq in (
            ("gold_daily_returns_3y", self.gold_daily_returns_3y),
            ("equity_daily_returns_3y", self.equity_daily_returns_3y),
        ):
            if seq is not None and any(r < -1.0 for r in seq):
                raise ValueError(f"{label} simple returns cannot be < -1.0.")
        return self


class GoldTechnicalInput(_StrictModel):
    """Block 3 technical agreement inputs (§5)."""

    trend: Optional[TrendDirection] = None
    rsi_signal: Optional[RsiSignal] = None
    macd_signal: Optional[MacdSignal] = None


class GoldMacroInput(_StrictModel):
    """Block 4 macro & hedge inputs (§6)."""

    real_rate_regime: Optional[RealRateRegime] = None
    risk_regime: Optional[MacroRiskRegime] = None


class GoldModelQualityInput(_StrictModel):
    """Block 5 ML accuracy, error stability, coverage & regime-match inputs (§7)."""

    mape: OptionalFiniteFloat = Field(default=None, ge=0.0)
    volatility_score: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    error_series: Optional[list[FiniteFloat]] = Field(default=None, max_length=5000)
    current_price: OptionalFiniteFloat = Field(default=None, gt=0.0)
    coverage_years: OptionalFiniteFloat = Field(default=None, ge=0.0)
    regime_match_score: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    training_regime_counts: Optional[dict[str, int]] = None
    current_macro_regime_key: Optional[str] = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_counts(self) -> "GoldModelQualityInput":
        if self.current_macro_regime_key is not None:
            stripped_key = self.current_macro_regime_key.strip()
            if not stripped_key or any(ord(ch) < 32 or ord(ch) == 127 for ch in stripped_key):
                raise ValueError("current_macro_regime_key must be a clean non-empty string.")
            self.current_macro_regime_key = stripped_key
        if self.training_regime_counts is not None:
            normalized_counts: dict[str, int] = {}
            for k, count in self.training_regime_counts.items():
                clean_k = k.strip()
                if not clean_k or any(ord(ch) < 32 or ord(ch) == 127 for ch in clean_k):
                    raise ValueError("training_regime_counts keys must be clean non-empty strings.")
                if clean_k in normalized_counts:
                    raise ValueError(
                        f"Duplicate training_regime_counts key after trimming: {clean_k!r}."
                    )
                if isinstance(count, bool) or count < 0:
                    raise ValueError("training_regime_counts values must be non-negative integers.")
                normalized_counts[clean_k] = int(count)
            self.training_regime_counts = normalized_counts
        return self


class GoldWeightConfig(_StrictModel):
    """Optional override of spec Block 1-5 weights (§8.1); defaults to exact spec weights."""

    w_fwd: FiniteFloat = Field(default=0.30, ge=0.0, le=1.0)
    w_risk: FiniteFloat = Field(default=0.25, ge=0.0, le=1.0)
    w_tech: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)
    w_macro: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)
    w_model: FiniteFloat = Field(default=0.15, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_sum(self) -> "GoldWeightConfig":
        total = self.w_fwd + self.w_risk + self.w_tech + self.w_macro + self.w_model
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Block weights must sum to 1.0, got {total:.6f}.")
        return self


class GoldDecisionRequest(_StrictModel):
    """Top-level payload for Gold Recommendation Engine (`DecisionScoreGold`)."""

    asset_symbol: str = Field(default="GC=F", min_length=1, max_length=32)
    evaluation_date: date
    forward: GoldForwardInput = Field(default_factory=GoldForwardInput)
    risk: GoldRiskInput = Field(default_factory=GoldRiskInput)
    technical: GoldTechnicalInput = Field(default_factory=GoldTechnicalInput)
    macro: GoldMacroInput = Field(default_factory=GoldMacroInput)
    model_quality: GoldModelQualityInput = Field(default_factory=GoldModelQualityInput)
    weights: GoldWeightConfig = Field(default_factory=GoldWeightConfig)

    @model_validator(mode="after")
    def validate_symbol(self) -> "GoldDecisionRequest":
        self.asset_symbol = self.asset_symbol.strip()
        if not self.asset_symbol:
            raise ValueError("asset_symbol must be non-empty.")
        return self


class RecommendationIssue(_StrictModel):
    """Structured missing-input, discrepancy, or validation issue."""

    code: str
    status: ValidityStatus
    message: str
    field_names: list[str] = Field(default_factory=list)


class SubScoreOutput(_StrictModel):
    """Atomic component score with explicit validity status."""

    name: str
    value: OptionalFiniteFloat = None
    status: ValidityStatus
    note: Optional[str] = None


class GoldBlockBreakdown(_StrictModel):
    """Detailed decomposition across Blocks 1-5 (`gold_v1.docx`)."""

    forward_composite: SubScoreOutput
    risk_composite: SubScoreOutput
    technical_composite: SubScoreOutput
    macro_composite: SubScoreOutput
    hedge_score: SubScoreOutput
    model_composite: SubScoreOutput
    sub_scores: dict[str, SubScoreOutput] = Field(default_factory=dict)


class GoldDecisionResponse(_StrictModel):
    """Structured `DecisionScoreGold` evaluation result."""

    asset_symbol: str
    evaluation_date: date
    overall_status: ValidityStatus
    pre_decision_score: OptionalFiniteFloat = None
    confidence: OptionalFiniteFloat = None
    confidence_multiplier: OptionalFiniteFloat = None
    decision_score: OptionalFiniteFloat = None
    recommendation: Optional[GoldRecommendationAction] = None
    blocks: GoldBlockBreakdown
    issues: list[RecommendationIssue] = Field(default_factory=list)
