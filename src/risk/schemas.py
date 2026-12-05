"""Pydantic v2 API contracts and service orchestration for WealthVault-AI Risk Engine."""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Optional

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator
from typing_extensions import Annotated

from src.risk.exceptions import RiskValidationError
from src.risk.metrics import (
    compute_annualized_volatility,
    compute_average_recovery_days,
    compute_historical_var_cvar,
    compute_max_drawdown,
    compute_sharpe_ratio,
    compute_simple_returns,
    compute_sortino_ratio,
    compute_volatility_clustering,
)
from src.risk.regime import EquityMarketRegime, RegimeThresholds, classify_market_regime
from src.risk.stress import apply_portfolio_stress_shocks, evaluate_crash_windows


def _validate_optional_finite(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected a finite numeric value, got {type(value).__name__}.")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"Numeric value must be finite, got {value!r}.")
    return 0.0 if num == 0.0 else num


def _validate_finite(value: Any) -> float:
    checked = _validate_optional_finite(value)
    if checked is None:
        raise ValueError("Numeric value cannot be None.")
    return checked


FiniteFloat = Annotated[float, BeforeValidator(_validate_finite)]
OptionalFiniteFloat = Annotated[Optional[float], BeforeValidator(_validate_optional_finite)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HistoricalVaROutput(_StrictModel):
    """Empirical historical Value-at-Risk and Conditional Value-at-Risk output."""

    confidence_level: float
    var_return: float
    var_loss: float
    cvar_return: float
    cvar_loss: float
    tail_sample_count: int


class RiskMetricsRequest(_StrictModel):
    """Input payload for portfolio/asset return, volatility, drawdown, VaR, and clustering."""

    subject_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    as_of_date: Optional[date] = None
    prices: Optional[list[FiniteFloat]] = Field(default=None, min_length=2, max_length=10_000)
    returns: Optional[list[FiniteFloat]] = Field(default=None, min_length=1, max_length=10_000)
    risk_free_returns: Optional[list[FiniteFloat]] = Field(
        default=None, min_length=1, max_length=10_000
    )
    confidence_level: FiniteFloat = Field(default=0.95, gt=0.0, lt=1.0)
    trading_days: int = Field(default=252, ge=1, le=366)

    @model_validator(mode="after")
    def validate_series_choice(self) -> "RiskMetricsRequest":
        if (self.prices is None and self.returns is None) or (
            self.prices is not None and self.returns is not None
        ):
            raise ValueError("Provide exactly one of prices or returns, never both.")
        if self.prices is not None and any(p <= 0.0 for p in self.prices):
            raise ValueError("prices must contain strictly positive numbers.")
        if self.returns is not None and any(r < -1.0 for r in self.returns):
            raise ValueError("returns cannot be < -1.0.")
        expected_len = len(self.prices) - 1 if self.prices is not None else len(self.returns or [])
        if self.risk_free_returns is not None and len(self.risk_free_returns) != expected_len:
            raise ValueError(
                f"risk_free_returns length ({len(self.risk_free_returns)}) must match return count ({expected_len})."
            )
        if self.subject_id is not None:
            cleaned = self.subject_id.strip()
            if not cleaned:
                raise ValueError("subject_id cannot be blank whitespace.")
            self.subject_id = cleaned
        return self


class RiskMetricsResponse(_StrictModel):
    """Structured quantitative risk analysis summary without fabricated fallbacks."""

    subject_id: Optional[str] = None
    as_of_date: Optional[date] = None
    observation_count: int
    return_count: int
    annualized_volatility: OptionalFiniteFloat = None
    sharpe_ratio: OptionalFiniteFloat = None
    sortino_ratio: OptionalFiniteFloat = None
    max_drawdown: OptionalFiniteFloat = None
    average_recovery_days: OptionalFiniteFloat = None
    historical_var: HistoricalVaROutput
    volatility_clustering: OptionalFiniteFloat = None
    notes: list[str] = Field(default_factory=list)


class RegimeThresholdsInput(_StrictModel):
    """Explicit un-defaulted caller thresholds for market-regime classification (`PRQ-07`)."""

    sigma_low: FiniteFloat = Field(..., ge=0.0)
    sigma_high: FiniteFloat = Field(..., ge=0.0)
    dd_mild: FiniteFloat = Field(..., ge=0.0, le=1.0)
    dd_severe: FiniteFloat = Field(..., ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_ordering(self) -> "RegimeThresholdsInput":
        if self.sigma_high < self.sigma_low:
            raise ValueError("sigma_high must be >= sigma_low.")
        if self.dd_severe < self.dd_mild:
            raise ValueError("dd_severe must be >= dd_mild.")
        return self


class RiskRegimeRequest(_StrictModel):
    """Input payload for 4-state equity market regime classification."""

    subject_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    as_of_date: Optional[date] = None
    index_prices: list[FiniteFloat] = Field(..., min_length=2, max_length=10_000)
    thresholds: RegimeThresholdsInput
    vol_window: int = Field(default=30, ge=2, le=2000)
    ma_short_window: int = Field(default=50, ge=1, le=2000)
    ma_long_window: int = Field(default=200, ge=1, le=5000)
    dd_window: Optional[int] = Field(default=None, ge=1, le=10_000)
    trading_days: int = Field(default=252, ge=1, le=366)


class RiskRegimeResponse(_StrictModel):
    """Classified market regime and diagnostic indicators."""

    subject_id: Optional[str] = None
    as_of_date: Optional[date] = None
    regime: EquityMarketRegime
    realized_volatility: float
    ma_short: float
    ma_long: float
    index_max_drawdown: float
    calibration_notice: str = (
        "Thresholds are caller-supplied parameters pending empirical Quant sign-off (PRQ-07)."
    )


class CrashWindowInput(_StrictModel):
    """Historical crash-window comparison inputs."""

    asset_returns: list[FiniteFloat] = Field(..., min_length=1, max_length=10_000)
    benchmark_returns: list[FiniteFloat] = Field(..., min_length=1, max_length=10_000)
    windows: list[tuple[int, int]] = Field(..., min_length=1, max_length=100)
    window_weights: Optional[list[FiniteFloat]] = Field(default=None, max_length=100)


class CrashWindowOutcomeOutput(_StrictModel):
    start_index: int
    end_index: int
    asset_return: float
    benchmark_return: float
    excess_return: float


class CrashWindowSummaryOutput(_StrictModel):
    weighted_mean_excess_return: float
    outcomes: list[CrashWindowOutcomeOutput]


class ShockScenarioOutput(_StrictModel):
    pre_stress_value: float
    post_stress_value: float
    pnl_amount: float
    portfolio_return: float
    portfolio_drawdown: float
    stressed_asset_values: dict[str, float]


class RiskStressRequest(_StrictModel):
    """Input payload for portfolio shock stress testing and/or historical crash windows."""

    subject_id: Optional[str] = Field(default=None, min_length=1, max_length=64)
    as_of_date: Optional[date] = None
    asset_values: Optional[dict[str, FiniteFloat]] = Field(
        default=None, min_length=1, max_length=2000
    )
    shock_fractions: Optional[dict[str, FiniteFloat]] = Field(default=None, max_length=2000)
    crash_analysis: Optional[CrashWindowInput] = None

    @model_validator(mode="after")
    def validate_modes(self) -> "RiskStressRequest":
        has_shock = self.asset_values is not None and self.shock_fractions is not None
        if self.asset_values is not None and self.shock_fractions is None:
            raise ValueError("shock_fractions must be provided when asset_values is set.")
        if self.shock_fractions is not None and self.asset_values is None:
            raise ValueError("asset_values must be provided when shock_fractions is set.")
        if not has_shock and self.crash_analysis is None:
            raise ValueError("Provide asset_values+shock_fractions and/or crash_analysis.")
        return self


class RiskStressResponse(_StrictModel):
    """Structured portfolio stress-test and historical crash-window output."""

    subject_id: Optional[str] = None
    as_of_date: Optional[date] = None
    shock_scenario: Optional[ShockScenarioOutput] = None
    crash_window_summary: Optional[CrashWindowSummaryOutput] = None


def evaluate_risk_metrics(request: RiskMetricsRequest) -> RiskMetricsResponse:
    """Compute return, volatility, Sharpe/Sortino, VaR/CVaR, drawdown, and clustering metrics."""
    notes: list[str] = []
    if request.prices is not None:
        rets = compute_simple_returns(request.prices)
        obs_count = len(request.prices)
        max_dd = compute_max_drawdown(request.prices)
        avg_rec = compute_average_recovery_days(request.prices)
        if avg_rec is None:
            notes.append("No completed drawdown recovery episode in price series.")
    else:
        assert request.returns is not None
        rets = list(request.returns)
        obs_count = len(rets)
        max_dd = None
        avg_rec = None
        notes.append("Drawdown and recovery omitted because only return series was supplied.")

    ann_vol: Optional[float] = None
    if len(rets) >= 2:
        ann_vol = compute_annualized_volatility(rets, trading_days=request.trading_days)
    else:
        notes.append("Annualized volatility requires at least 2 return observations.")

    sharpe: Optional[float] = None
    if len(rets) >= 2:
        try:
            sharpe = compute_sharpe_ratio(
                rets,
                request.risk_free_returns,
                trading_days=request.trading_days,
            )
        except RiskValidationError as exc:
            notes.append(f"Sharpe ratio omitted: {exc}")
    else:
        notes.append("Sharpe ratio requires at least 2 return observations.")

    sortino: Optional[float] = None
    try:
        sortino = compute_sortino_ratio(
            rets,
            request.risk_free_returns,
            trading_days=request.trading_days,
        )
    except RiskValidationError as exc:
        notes.append(f"Sortino ratio omitted: {exc}")

    var_res = compute_historical_var_cvar(rets, confidence_level=request.confidence_level)

    clustering: Optional[float] = None
    if len(rets) >= 3:
        try:
            clustering = compute_volatility_clustering(rets)
        except RiskValidationError as exc:
            notes.append(f"Volatility clustering omitted: {exc}")
    else:
        notes.append("Volatility clustering requires at least 3 return observations.")

    return RiskMetricsResponse(
        subject_id=request.subject_id,
        as_of_date=request.as_of_date,
        observation_count=obs_count,
        return_count=len(rets),
        annualized_volatility=ann_vol,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        max_drawdown=max_dd,
        average_recovery_days=avg_rec,
        historical_var=HistoricalVaROutput(
            confidence_level=var_res.confidence_level,
            var_return=var_res.var_return,
            var_loss=var_res.var_loss,
            cvar_return=var_res.cvar_return,
            cvar_loss=var_res.cvar_loss,
            tail_sample_count=var_res.tail_sample_count,
        ),
        volatility_clustering=clustering,
        notes=notes,
    )


def evaluate_risk_regime(request: RiskRegimeRequest) -> RiskRegimeResponse:
    """Classify market regime via explicit caller thresholds."""
    thresholds = RegimeThresholds(
        sigma_low=request.thresholds.sigma_low,
        sigma_high=request.thresholds.sigma_high,
        dd_mild=request.thresholds.dd_mild,
        dd_severe=request.thresholds.dd_severe,
    )
    out = classify_market_regime(
        request.index_prices,
        thresholds,
        vol_window=request.vol_window,
        ma_short_window=request.ma_short_window,
        ma_long_window=request.ma_long_window,
        dd_window=request.dd_window,
        trading_days=request.trading_days,
    )
    return RiskRegimeResponse(
        subject_id=request.subject_id,
        as_of_date=request.as_of_date,
        regime=out.regime,
        realized_volatility=out.realized_volatility,
        ma_short=out.ma_short,
        ma_long=out.ma_long,
        index_max_drawdown=out.index_max_drawdown,
    )


def evaluate_risk_stress(request: RiskStressRequest) -> RiskStressResponse:
    """Evaluate portfolio stress shock scenario and/or historical crash windows."""
    shock_out: Optional[ShockScenarioOutput] = None
    if request.asset_values is not None and request.shock_fractions is not None:
        res = apply_portfolio_stress_shocks(request.asset_values, request.shock_fractions)
        shock_out = ShockScenarioOutput(
            pre_stress_value=res.pre_stress_value,
            post_stress_value=res.post_stress_value,
            pnl_amount=res.pnl_amount,
            portfolio_return=res.portfolio_return,
            portfolio_drawdown=res.portfolio_drawdown,
            stressed_asset_values=res.stressed_asset_values,
        )

    crash_out: Optional[CrashWindowSummaryOutput] = None
    if request.crash_analysis is not None:
        mean_ex, outcomes = evaluate_crash_windows(
            request.crash_analysis.asset_returns,
            request.crash_analysis.benchmark_returns,
            request.crash_analysis.windows,
            window_weights=request.crash_analysis.window_weights,
        )
        crash_out = CrashWindowSummaryOutput(
            weighted_mean_excess_return=mean_ex,
            outcomes=[
                CrashWindowOutcomeOutput(
                    start_index=o.start_index,
                    end_index=o.end_index,
                    asset_return=o.asset_return,
                    benchmark_return=o.benchmark_return,
                    excess_return=o.excess_return,
                )
                for o in outcomes
            ],
        )

    return RiskStressResponse(
        subject_id=request.subject_id,
        as_of_date=request.as_of_date,
        shock_scenario=shock_out,
        crash_window_summary=crash_out,
    )
