"""Pydantic v2 contracts for the 12-Layer Mutual Fund Engine (`mutual_funds _engine_1.pdf`)."""

from __future__ import annotations

from datetime import date
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.financial.enums import ValidityStatus
from src.portfolio.schemas import FiniteFloat, OptionalFiniteFloat


class FundPlanType(str, Enum):
    DIRECT = "DIRECT"
    REGULAR = "REGULAR"


class FundTaxCategory(str, Enum):
    EQUITY = "Equity"
    NON_EQUITY = "NonEquity"


class FundRole(str, Enum):
    CORE = "CORE"
    SATELLITE = "SATELLITE"


class FundRiskBucket(str, Enum):
    CONSERVATIVE = "Conservative"
    MODERATE = "Moderate"
    AGGRESSIVE = "Aggressive"


class FundHorizonBucket(str, Enum):
    SHORT = "Short"
    MEDIUM = "Medium"
    LONG = "Long"
    VERY_LONG = "VeryLong"


class FundRecommendationAction(str, Enum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    HOLD = "HOLD"
    TRIM = "TRIM"
    SELL = "SELL"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FundPrimitiveMetrics(_StrictModel):
    """Caller-supplied scalar metrics overriding or supplementing raw time-series derivation."""

    sharpe_3y: OptionalFiniteFloat = None
    sortino_3y: OptionalFiniteFloat = None
    max_drawdown_3y_signed: OptionalFiniteFloat = Field(
        default=None,
        ge=-1.0,
        le=0.0,
        description="Signed 3Y drawdown (C_t - Peak_t)/Peak_t in [-1, 0].",
    )
    hit_ratio_3y: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)

    alpha_mean: OptionalFiniteFloat = None
    alpha_vol: OptionalFiniteFloat = Field(default=None, ge=0.0)
    alpha_hit: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    ir_mean: OptionalFiniteFloat = None
    upside_capture: OptionalFiniteFloat = None
    downside_capture: OptionalFiniteFloat = None
    alpha_trend: OptionalFiniteFloat = None

    forward_alpha_trend: OptionalFiniteFloat = None
    hit_change: OptionalFiniteFloat = None
    avg_flow_6m: OptionalFiniteFloat = None
    ret_1y: OptionalFiniteFloat = Field(default=None, ge=-1.0)
    ret_3y: OptionalFiniteFloat = Field(default=None, ge=-1.0)
    benchmark_ret_3y: OptionalFiniteFloat = Field(default=None, ge=-1.0)

    active_share: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    style_var_size: OptionalFiniteFloat = Field(default=None, ge=0.0)
    style_var_value: OptionalFiniteFloat = Field(default=None, ge=0.0)
    sector_drift: OptionalFiniteFloat = Field(default=None, ge=0.0)
    turnover_avg: OptionalFiniteFloat = Field(default=None, ge=0.0)
    non_consensus_pos: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    strategy_dev: OptionalFiniteFloat = Field(default=None, ge=0.0)

    cvar_95_return: OptionalFiniteFloat = Field(default=None, ge=-1.0, le=1.0)
    crash_excess: OptionalFiniteFloat = None
    recovery_avg_days: OptionalFiniteFloat = Field(default=None, ge=0.0)
    vol_cluster: OptionalFiniteFloat = Field(default=None, ge=-1.0, le=1.0)

    regime_excess_ret: OptionalFiniteFloat = None
    regime_sharpe: OptionalFiniteFloat = None
    time_trend_composite: OptionalFiniteFloat = None
    time_variance_composite: OptionalFiniteFloat = Field(default=None, ge=0.0)


class MutualFundInput(_StrictModel):
    """Peer-comparable mutual fund metadata, optional time-series, and scalar primitives."""

    fund_id: str = Field(..., min_length=1, max_length=64)
    category: str = Field(..., min_length=1, max_length=64)
    broad_asset_class: str = Field(default="Equity", min_length=1, max_length=32)
    plan_type: FundPlanType = FundPlanType.DIRECT
    tax_category: FundTaxCategory = FundTaxCategory.EQUITY
    expense_ratio: OptionalFiniteFloat = Field(default=None, ge=0.0, le=0.10)
    fund_age_years: OptionalFiniteFloat = Field(default=None, ge=0.0)
    manager_tenure_years: OptionalFiniteFloat = Field(default=None, ge=0.0)

    # Optional time series (daily simple returns >= -1.0)
    daily_returns: Optional[list[FiniteFloat]] = Field(default=None, max_length=5000)
    benchmark_daily_returns: Optional[list[FiniteFloat]] = Field(
        default=None, max_length=5000
    )
    risk_free_daily_returns: Optional[list[FiniteFloat]] = Field(
        default=None, max_length=5000
    )

    # Optional AUM & monthly flows
    monthly_aum: Optional[list[FiniteFloat]] = Field(default=None, max_length=600)
    monthly_returns: Optional[list[FiniteFloat]] = Field(default=None, max_length=600)

    # Optional portfolio snapshot holdings & sector history
    holding_weights: Optional[dict[str, FiniteFloat]] = Field(default=None, max_length=1000)
    benchmark_holding_weights: Optional[dict[str, FiniteFloat]] = Field(
        default=None, max_length=1000
    )
    sector_weights_quarterly: Optional[list[dict[str, FiniteFloat]]] = Field(
        default=None, max_length=120
    )

    # Optional precomputed / overriding primitives
    primitives: FundPrimitiveMetrics = Field(default_factory=FundPrimitiveMetrics)

    # Churn-control prior state (§16.5)
    previous_decision_score: OptionalFiniteFloat = Field(default=None, ge=0.0, le=1.0)
    previous_recommendation: Optional[FundRecommendationAction] = None
    previous_evaluation_date: Optional[date] = None

    @model_validator(mode="after")
    def validate_fund_series(self) -> "MutualFundInput":
        self.fund_id = self.fund_id.strip()
        self.category = self.category.strip()
        if not self.fund_id or not self.category:
            raise ValueError("fund_id and category must be non-empty.")
        for label, seq in (
            ("daily_returns", self.daily_returns),
            ("benchmark_daily_returns", self.benchmark_daily_returns),
            ("monthly_returns", self.monthly_returns),
        ):
            if seq is not None and any(r < -1.0 for r in seq):
                raise ValueError(f"{label} simple returns cannot be < -1.0.")
        if self.monthly_aum is not None and any(a <= 0.0 for a in self.monthly_aum):
            raise ValueError("monthly_aum values must be > 0.")
        if (
            self.daily_returns is not None
            and self.benchmark_daily_returns is not None
            and len(self.daily_returns) != len(self.benchmark_daily_returns)
        ):
            raise ValueError("daily_returns and benchmark_daily_returns must have equal length.")
        if (
            self.daily_returns is not None
            and self.risk_free_daily_returns is not None
            and len(self.daily_returns) != len(self.risk_free_daily_returns)
        ):
            raise ValueError("daily_returns and risk_free_daily_returns must have equal length.")
        if (
            self.monthly_aum is not None
            and self.monthly_returns is not None
            and len(self.monthly_aum) != len(self.monthly_returns)
        ):
            raise ValueError("monthly_aum and monthly_returns must have equal length.")
        return self


class MutualFundConfig(_StrictModel):
    """Configurable Section 6.5 & 16 parameters."""

    alpha_decay_trend_threshold: FiniteFloat = Field(
        default=0.01,
        ge=0.0,
        description="Minimum negative slope magnitude |AlphaTrend| to trigger 0.20 decay penalty (§6.5).",
    )
    min_peer_category_size: int = Field(default=15, ge=2)
    expense_epsilon: FiniteFloat = Field(default=1e-4, gt=0.0)


class MutualFundEvaluationRequest(_StrictModel):
    """Peer-set payload for 12-Layer Mutual Fund evaluation."""

    evaluation_date: date
    funds: list[MutualFundInput] = Field(..., min_length=1, max_length=500)
    crash_windows: Optional[list[tuple[int, int]]] = Field(default=None, max_length=50)
    crash_window_weights: Optional[list[FiniteFloat]] = Field(default=None, max_length=50)
    config: MutualFundConfig = Field(default_factory=MutualFundConfig)

    @model_validator(mode="after")
    def validate_unique_funds(self) -> "MutualFundEvaluationRequest":
        seen: set[str] = set()
        for f in self.funds:
            if f.fund_id in seen:
                raise ValueError(f"Duplicate fund_id {f.fund_id!r} in evaluation peer set.")
            seen.add(f.fund_id)
        return self


class MutualFundLayerBreakdown(_StrictModel):
    """All nine normalized layer inputs entering Layer 12 (§16.1)."""

    fundamental_quality: float
    manager_skill: float
    forward_outperformance_prob: float
    regime_robustness: float
    portfolio_quality: float
    edge_score: float
    risk_behavior: float
    time_structure: float
    cost_efficiency: float
    skill_decay_flag: bool


class InvestorDecisionProfile(_StrictModel):
    """Layer 10 investor suitability outputs (§14)."""

    core_likelihood: float
    role: FundRole
    sip_preference: float
    sip_suitable: bool
    lump_sum_preferred: bool
    risk_score_raw: float
    risk_bucket: FundRiskBucket
    horizon_bucket: FundHorizonBucket


class FundDecisionResult(_StrictModel):
    """Complete per-fund evaluation output (§16 & §17)."""

    fund_id: str
    category: str
    peer_group_size: int
    used_broad_peer_fallback: bool
    data_coverage: float
    confidence: float
    raw_decision_score: float
    decision_score: float
    recommendation: FundRecommendationAction
    churn_controlled: bool
    validity_status: ValidityStatus
    layers: MutualFundLayerBreakdown
    investor_profile: InvestorDecisionProfile
    raw_primitives: dict[str, OptionalFiniteFloat] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class MutualFundEvaluationResponse(_StrictModel):
    """Peer-evaluated response across all submitted mutual funds."""

    evaluation_date: date
    fund_count: int
    results: list[FundDecisionResult] = Field(default_factory=list)
