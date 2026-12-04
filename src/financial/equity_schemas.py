"""Pydantic v2 request and response contracts for Multi-Factor Equity Scoring."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from src.financial.enums import ValidityStatus
from src.financial.equity_enums import EquityRecommendationAction, PeerGroupScope
from src.financial.schemas import FiniteFloat, OptionalFiniteFloat, ValidationIssue
from src.risk.regime import EquityMarketRegime


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _validate_non_bool_int(value: Any, *, ge: int = 0, le: Optional[int] = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Expected integer, got {type(value).__name__}.")
    if value < ge or (le is not None and value > le):
        raise ValueError(f"Integer {value} out of allowed bounds [{ge}, {le}].")
    return value


class EquityPriceSeriesInput(_StrictModel):
    """Point-in-time price and liquidity inputs (`wealth_vault_app` §1.1 & `modified` §3.1)."""

    adjusted_close_prices: Optional[list[FiniteFloat]] = Field(
        default=None,
        max_length=5000,
        description="Chronological adjusted closing prices strictly up to as_of_date.",
    )
    daily_traded_values: Optional[list[FiniteFloat]] = Field(
        default=None,
        max_length=5000,
        description="Optional chronological daily traded value (volume * price).",
    )
    current_price: OptionalFiniteFloat = None
    ma50: OptionalFiniteFloat = None
    ret_1d: OptionalFiniteFloat = None
    ret_1w: OptionalFiniteFloat = None
    ret_1m: OptionalFiniteFloat = None
    ret_3m: OptionalFiniteFloat = None
    ret_6m: OptionalFiniteFloat = None
    ret_12m: OptionalFiniteFloat = None
    annualized_volatility_1y: OptionalFiniteFloat = None
    sharpe_ratio: OptionalFiniteFloat = None
    sortino_ratio: OptionalFiniteFloat = None
    max_drawdown_1y: OptionalFiniteFloat = None

    @field_validator("adjusted_close_prices")
    @classmethod
    def validate_prices_positive(
        cls, value: Optional[list[float]]
    ) -> Optional[list[float]]:
        if value is not None and any(p <= 0.0 for p in value):
            raise ValueError("adjusted_close_prices must contain strictly positive prices.")
        return value

    @field_validator("daily_traded_values")
    @classmethod
    def validate_traded_values_non_negative(
        cls, value: Optional[list[float]]
    ) -> Optional[list[float]]:
        if value is not None and any(v < 0.0 for v in value):
            raise ValueError("daily_traded_values must be non-negative.")
        return value

    @field_validator("current_price", "ma50", "annualized_volatility_1y")
    @classmethod
    def validate_positive_or_non_neg_price(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0.0:
            raise ValueError("Price/MA50/volatility overrides must be >= 0.")
        return value

    @field_validator("max_drawdown_1y")
    @classmethod
    def validate_mdd_bounds(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and (value < 0.0 or value > 1.0):
            raise ValueError("max_drawdown_1y must be a non-negative magnitude in [0, 1].")
        return value


class EquityFundamentalPointInTimeInput(_StrictModel):
    """Latest point-in-time annual/TTM & valuation inputs (§1.2 + `modified` §4.1)."""

    net_income_latest: OptionalFiniteFloat = None
    equity_latest: OptionalFiniteFloat = None
    revenue_latest: OptionalFiniteFloat = None
    revenue_1y_ago: OptionalFiniteFloat = None
    operating_profit_latest: OptionalFiniteFloat = None
    rnd_expense_latest: OptionalFiniteFloat = None
    debt_latest: OptionalFiniteFloat = None
    enterprise_value: OptionalFiniteFloat = None
    ebitda_latest: OptionalFiniteFloat = None
    free_cash_flow_latest: OptionalFiniteFloat = None
    market_cap: OptionalFiniteFloat = None
    eps_latest: OptionalFiniteFloat = None

    # Optional precomputed raw multiples/ratios when upstream supplies them directly
    roe: OptionalFiniteFloat = None
    rev_growth_yoy: OptionalFiniteFloat = None
    profit_margin: OptionalFiniteFloat = None
    rnd_intensity: OptionalFiniteFloat = None
    debt_to_equity: OptionalFiniteFloat = None
    pe_ratio: OptionalFiniteFloat = None
    ev_to_ebitda: OptionalFiniteFloat = None
    fcf_yield: OptionalFiniteFloat = None

    @field_validator("rnd_expense_latest", "debt_latest", "market_cap")
    @classmethod
    def validate_non_negative_items(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and value < 0.0:
            raise ValueError("R&D expense, debt, and market_cap cannot be negative.")
        return value


class EquityQuarterlyPointInTimeInput(_StrictModel):
    """Latest quarter Q_0 and prior-year quarter Q_{-4} inputs (§1.3)."""

    revenue_q0: OptionalFiniteFloat = None
    revenue_q_minus_4: OptionalFiniteFloat = None
    eps_q0: OptionalFiniteFloat = None
    eps_q_minus_4: OptionalFiniteFloat = None
    operating_profit_q0: OptionalFiniteFloat = None
    operating_profit_q_minus_4: OptionalFiniteFloat = None

    # Optional direct overrides
    rev_yoy: OptionalFiniteFloat = None
    eps_yoy: OptionalFiniteFloat = None
    margin_level_q0: OptionalFiniteFloat = None
    margin_change_yoy: OptionalFiniteFloat = None


class EquityUspInput(_StrictModel):
    """Qualitative & structural USP inputs (§1.4 + `modified` §5)."""

    last_3y_net_incomes: Optional[list[FiniteFloat]] = Field(
        default=None,
        description="Up to/at least 3 latest annual net income observations for USP2.",
    )
    profitable_years_last_3: Optional[int] = Field(default=None, ge=0, le=3)

    # Optional extension (`modified` §5) sub-scores in [0, 1]
    usp_strength: OptionalFiniteFloat = None
    replace_score: OptionalFiniteFloat = None
    dur_roic_score: OptionalFiniteFloat = None
    dur_margin_score: OptionalFiniteFloat = None
    patents_score: OptionalFiniteFloat = None

    @field_validator("profitable_years_last_3", mode="before")
    @classmethod
    def validate_prof_years(cls, value: Any) -> Optional[int]:
        if value is None:
            return None
        return _validate_non_bool_int(value, ge=0, le=3)

    @field_validator(
        "usp_strength",
        "replace_score",
        "dur_roic_score",
        "dur_margin_score",
        "patents_score",
    )
    @classmethod
    def validate_unit_scores(cls, value: Optional[float]) -> Optional[float]:
        if value is not None and (value < 0.0 or value > 1.0):
            raise ValueError("Precomputed USP extension sub-scores must lie in [0, 1].")
        return value


class EquityChurnStateInput(_StrictModel):
    """Prior recommendation state for 14-day / 0.10-delta churn control (§7.2)."""

    previous_decision_score: FiniteFloat
    previous_recommendation: EquityRecommendationAction
    previous_date: date

    @field_validator("previous_decision_score")
    @classmethod
    def validate_prev_score(cls, value: float) -> float:
        if value < 0.0 or value > 1.0:
            raise ValueError("previous_decision_score must lie in [0, 1].")
        return value


class EquityStockInput(_StrictModel):
    """Point-in-time single-stock input record for cross-sectional equity scoring."""

    ticker: str = Field(..., min_length=1, max_length=32)
    sector: str = Field(..., min_length=1, max_length=64)
    is_innovation_sector: Optional[bool] = None
    available_as_of: Optional[date] = Field(
        default=None,
        description="Public availability date of latest statement; rejected if > request.as_of_date.",
    )
    prices: EquityPriceSeriesInput = Field(default_factory=EquityPriceSeriesInput)
    fundamentals: EquityFundamentalPointInTimeInput = Field(
        default_factory=EquityFundamentalPointInTimeInput
    )
    quarterly: EquityQuarterlyPointInTimeInput = Field(
        default_factory=EquityQuarterlyPointInTimeInput
    )
    usp: EquityUspInput = Field(default_factory=EquityUspInput)
    previous_state: Optional[EquityChurnStateInput] = None
    portfolio_weight: OptionalFiniteFloat = None

    @model_validator(mode="after")
    def strip_identifiers(self) -> "EquityStockInput":
        self.ticker = self.ticker.strip()
        self.sector = self.sector.strip()
        if not self.ticker or not self.sector:
            raise ValueError("ticker and sector must be non-empty.")
        if self.portfolio_weight is not None and (
            self.portfolio_weight < 0.0 or self.portfolio_weight > 1.0
        ):
            raise ValueError("portfolio_weight must lie in [0, 1].")
        return self


class MacroRegimeFlags(_StrictModel):
    """Caller-supplied binary macro overlay flags (`wealth_vault_app` §1.5 & §5)."""

    macro_hv: Literal[0, 1]
    macro_ro: Literal[0, 1]


class SectorUspWeights(_StrictModel):
    """Sector-dependent USP weights (`modified` §5.2 Equations 40-42)."""

    w_strength: FiniteFloat
    w_replaceability: FiniteFloat
    w_durability: FiniteFloat

    @model_validator(mode="after")
    def validate_simplex(self) -> "SectorUspWeights":
        if self.w_strength < 0.0 or self.w_replaceability < 0.0 or self.w_durability < 0.0:
            raise ValueError("Sector USP weights must be >= 0.")
        total = self.w_strength + self.w_replaceability + self.w_durability
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Sector USP weights must sum to 1.0, got {total:.6f}.")
        return self


class RegimeFactorGroupWeights(_StrictModel):
    """Regime-specific weights over `(F, M, R, V, U)` (`modified` §6.3 Eqs. 48-49)."""

    w_fundamental: FiniteFloat
    w_momentum: FiniteFloat
    w_risk: FiniteFloat
    w_value: FiniteFloat
    w_usp: FiniteFloat

    @model_validator(mode="after")
    def validate_simplex(self) -> "RegimeFactorGroupWeights":
        weights = (
            self.w_fundamental,
            self.w_momentum,
            self.w_risk,
            self.w_value,
            self.w_usp,
        )
        if any(w < 0.0 for w in weights):
            raise ValueError("Regime factor group weights must be >= 0.")
        total = sum(weights)
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Regime factor group weights must sum to 1.0, got {total:.6f}.")
        return self


class MomentumHorizonWeights(_StrictModel):
    """Medium-term momentum horizon weights (`modified` §3.2 Eqs. 25-28)."""

    w_1m: FiniteFloat
    w_3m: FiniteFloat
    w_6m: FiniteFloat
    w_12m: FiniteFloat

    @model_validator(mode="after")
    def validate_simplex(self) -> "MomentumHorizonWeights":
        vals = (self.w_1m, self.w_3m, self.w_6m, self.w_12m)
        if any(v < 0.0 for v in vals):
            raise ValueError("Momentum horizon weights must be >= 0.")
        if abs(sum(vals) - 1.0) > 1e-6:
            raise ValueError(f"Momentum horizon weights must sum to 1.0, got {sum(vals):.6f}.")
        return self


class EquityScoringPolicyConfig(_StrictModel):
    """Configurable parameters for base scoring and production-grade extensions."""

    min_sector_peer_size: int = Field(default=20, ge=2, le=5000)
    winsor_quantile: FiniteFloat = Field(
        default=0.0,
        description="Rank tail clipping fraction in [0, 0.25); 0 disables winsorization.",
    )
    shrinkage_k: FiniteFloat = Field(
        default=0.0,
        description="Empirical-Bayes shrinkage hyperparameter k >= 0; 0 disables shrinkage.",
    )
    churn_score_delta: FiniteFloat = 0.10
    churn_min_days: int = Field(default=14, ge=0, le=3650)
    risk_free_rate_annual: FiniteFloat = 0.0
    sector_de_thresholds: dict[str, FiniteFloat] = Field(default_factory=dict)
    innovation_sectors: list[str] = Field(default_factory=list)
    sector_usp_weights: dict[str, SectorUspWeights] = Field(default_factory=dict)
    momentum_horizon_weights: Optional[MomentumHorizonWeights] = None
    regime_group_weights: dict[EquityMarketRegime, RegimeFactorGroupWeights] = Field(
        default_factory=dict
    )
    empirical_factor_weights: dict[str, FiniteFloat] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_config(self) -> "EquityScoringPolicyConfig":
        if self.winsor_quantile < 0.0 or self.winsor_quantile >= 0.25:
            raise ValueError("winsor_quantile must lie in [0.0, 0.25).")
        if self.shrinkage_k < 0.0:
            raise ValueError("shrinkage_k must be >= 0.")
        if self.churn_score_delta < 0.0 or self.churn_score_delta > 1.0:
            raise ValueError("churn_score_delta must lie in [0, 1].")
        if self.risk_free_rate_annual <= -1.0:
            raise ValueError("risk_free_rate_annual must be > -1.0.")
        for s, val in self.sector_de_thresholds.items():
            if val <= 0.0:
                raise ValueError(f"sector_de_thresholds[{s!r}] must be > 0.")
        for k, val in self.empirical_factor_weights.items():
            if val < 0.0:
                raise ValueError(f"empirical_factor_weights[{k!r}] must be >= 0.")
        if self.empirical_factor_weights:
            total = sum(self.empirical_factor_weights.values())
            if abs(total - 1.0) > 1e-6:
                raise ValueError(f"empirical_factor_weights must sum to 1.0, got {total:.6f}.")
        return self


class FactorEfficacyObservation(_StrictModel):
    """Single historical cross-sectional factor snapshot used for IC/RankIC weights (§2.2)."""

    evaluation_date: date
    factor_scores_by_ticker: dict[str, dict[str, FiniteFloat]]
    forward_excess_returns_by_ticker: dict[str, FiniteFloat]


class EquityMarketContextInput(_StrictModel):
    """Optional market index context for 4-state `EquityMarketRegime` classification."""

    regime: Optional[EquityMarketRegime] = None
    index_prices: Optional[list[FiniteFloat]] = Field(default=None, max_length=5000)
    sigma_low: OptionalFiniteFloat = None
    sigma_high: OptionalFiniteFloat = None
    dd_mild: OptionalFiniteFloat = None
    dd_severe: OptionalFiniteFloat = None

    @field_validator("index_prices")
    @classmethod
    def validate_index_prices(cls, value: Optional[list[float]]) -> Optional[list[float]]:
        if value is not None and any(p <= 0.0 for p in value):
            raise ValueError("index_prices must contain strictly positive numbers.")
        return value


class EquityScoringRequest(_StrictModel):
    """Top-level request payload for Multi-Factor Equity Scoring."""

    as_of_date: date
    stocks: list[EquityStockInput] = Field(..., min_length=1, max_length=2000)
    macro_flags: MacroRegimeFlags
    policy: EquityScoringPolicyConfig = Field(default_factory=EquityScoringPolicyConfig)
    market_context: Optional[EquityMarketContextInput] = None
    historical_factor_windows: Optional[list[FactorEfficacyObservation]] = None
    ic_alpha1: FiniteFloat = 0.45
    ic_alpha2: FiniteFloat = 0.45
    ic_alpha3: FiniteFloat = 0.10
    ic_epsilon: FiniteFloat = 1e-6

    @model_validator(mode="after")
    def validate_unique_tickers(self) -> "EquityScoringRequest":
        seen: set[str] = set()
        for stock in self.stocks:
            if stock.ticker in seen:
                raise ValueError(f"Duplicate ticker in universe: {stock.ticker!r}.")
            seen.add(stock.ticker)
        if self.ic_alpha1 < 0.0 or self.ic_alpha2 < 0.0 or self.ic_alpha3 < 0.0:
            raise ValueError("IC weighting hyperparameters alpha1..alpha3 must be >= 0.")
        if self.ic_epsilon <= 0.0:
            raise ValueError("ic_epsilon must be > 0.")
        return self


class EquityFactorBreakdown(_StrictModel):
    """Core composite scores on [0, 1] (`wealth_vault_app` §8.3 + extensions)."""

    fundamental_composite: float
    momentum_score: float
    risk_score: float
    business_quality_score: float
    adj_business_quality: float
    quarterly_score: float
    fundamental_score: float
    usp_score: float
    baseline_health: float
    # Additive extensions from `wealth_vault_app_modified).pdf`
    momentum_score_star: Optional[float] = None
    risk_adj_return_score: Optional[float] = None
    value_score: Optional[float] = None
    usp_score_star: Optional[float] = None
    optimized_weighted_score: Optional[float] = None
    final_score_regime: Optional[float] = None


class EquityMacroWeightsOutput(_StrictModel):
    """Regime-dependent `(w_F, w_M, w_R)` weights (§5.1 & §8.3)."""

    w_fundamental: float
    w_momentum: float
    w_risk: float
    macro_hv: Literal[0, 1]
    macro_ro: Literal[0, 1]


class EquityDerivedFieldsOutput(_StrictModel):
    """Raw derived financial, quarterly, and price metrics (§8.2 & §8.3)."""

    momentum_raw: Optional[float] = None
    trend_filter: Optional[Literal[0, 1]] = None
    returns_1m: Optional[float] = None
    returns_3m: Optional[float] = None
    returns_6m: Optional[float] = None
    returns_12m: Optional[float] = None
    volatility: Optional[float] = None
    sharpe_ratio: Optional[float] = None
    sortino_ratio: Optional[float] = None
    max_drawdown: Optional[float] = None
    ma50: Optional[float] = None
    current_price: Optional[float] = None
    roe: Optional[float] = None
    rev_growth: Optional[float] = None
    profit_margin: Optional[float] = None
    rd_intensity: Optional[float] = None
    de_ratio: Optional[float] = None
    pe_ratio: Optional[float] = None
    ev_to_ebitda: Optional[float] = None
    fcf_yield: Optional[float] = None
    rev_yoy: Optional[float] = None
    eps_yoy: Optional[float] = None
    margin_level: Optional[float] = None
    margin_change_yoy: Optional[float] = None
    usp2: Optional[float] = None
    usp3: Optional[float] = None


class EquityStockScoreResult(_StrictModel):
    """Per-stock scoring contract (`wealth_vault_app` §8.3 + provenance)."""

    ticker: str
    sector: str
    as_of_date: date
    peer_scope_used: PeerGroupScope
    peer_group_size: int
    decision_score: float
    raw_recommendation: EquityRecommendationAction
    recommendation: EquityRecommendationAction
    churn_override_applied: bool
    validity_status: ValidityStatus
    data_coverage_pct: float
    factor_breakdown: EquityFactorBreakdown
    macro_weights: EquityMacroWeightsOutput
    derived_fields: EquityDerivedFieldsOutput
    atomic_scores: dict[str, float]
    issues: list[ValidationIssue] = Field(default_factory=list)


class FactorPredictiveEfficacy(_StrictModel):
    """Stability-adjusted IC/RankIC output (`modified` §2.2-2.4 Eqs. 11-20)."""

    factor_name: str
    mean_ic: Optional[float] = None
    ic_std: Optional[float] = None
    mean_rank_ic: Optional[float] = None
    rank_ic_std: Optional[float] = None
    pooled_abs_corr: Optional[float] = None
    predictive_strength: float
    weight: float


class EquityScoringResponse(_StrictModel):
    """Universe-level response from the Multi-Factor Equity Scoring Engine."""

    as_of_date: date
    regime_classified: Optional[EquityMarketRegime] = None
    regime_realized_volatility: Optional[float] = None
    regime_ma_short: Optional[float] = None
    regime_ma_long: Optional[float] = None
    regime_index_max_drawdown: Optional[float] = None
    empirical_factor_weights: dict[str, float] = Field(default_factory=dict)
    factor_efficacy_report: list[FactorPredictiveEfficacy] = Field(default_factory=list)
    results: list[EquityStockScoreResult]
    universe_issues: list[ValidationIssue] = Field(default_factory=list)
