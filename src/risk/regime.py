"""Equity market regime detection per WealthVault-AI Section 6 specification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence

from src.risk._validation import (
    canonical_zero,
    validate_finite_number,
    validate_float_sequence,
    validate_positive_int,
)
from src.risk.exceptions import RiskValidationError
from src.risk.metrics import (
    compute_annualized_volatility,
    compute_max_drawdown,
    compute_simple_returns,
)


class EquityMarketRegime(str, Enum):
    """Four-state equity market regime taxonomy."""

    LOW_VOL_UPTREND = "LowVol-UpTrend"
    LOW_VOL_DOWNTREND = "LowVol-DownTrend"
    HIGH_VOL_CORRECTION = "HighVol-Correction"
    CRISIS = "Crisis"


@dataclass(frozen=True)
class RegimeThresholds:
    """Explicit caller-supplied regime boundary thresholds (pending calibration).

    Per WealthVault-AI Section 6.2, these thresholds are design parameters that
    must be calibrated empirically before production sign-off; therefore no
    hardcoded default numbers are baked into this dataclass.
    """

    sigma_low: float
    sigma_high: float
    dd_mild: float
    dd_severe: float

    def __post_init__(self) -> None:
        s_low = validate_finite_number(self.sigma_low, field_name="sigma_low")
        s_high = validate_finite_number(self.sigma_high, field_name="sigma_high")
        d_mild = validate_finite_number(self.dd_mild, field_name="dd_mild")
        d_severe = validate_finite_number(self.dd_severe, field_name="dd_severe")

        if s_low < 0.0:
            raise RiskValidationError(f"sigma_low must be >= 0, got {s_low}.")
        if s_high < s_low:
            raise RiskValidationError(
                f"sigma_high ({s_high}) must be >= sigma_low ({s_low})."
            )
        if d_mild < 0.0 or d_mild > 1.0:
            raise RiskValidationError(f"dd_mild must lie in [0, 1], got {d_mild}.")
        if d_severe < d_mild or d_severe > 1.0:
            raise RiskValidationError(
                f"dd_severe ({d_severe}) must lie in [dd_mild={d_mild}, 1]."
            )

        object.__setattr__(self, "sigma_low", s_low)
        object.__setattr__(self, "sigma_high", s_high)
        object.__setattr__(self, "dd_mild", d_mild)
        object.__setattr__(self, "dd_severe", d_severe)


@dataclass(frozen=True)
class MarketRegimeAssessment:
    """Diagnostic indicators and classified market regime for an index series."""

    regime: EquityMarketRegime
    realized_volatility: float
    ma_short: float
    ma_long: float
    index_max_drawdown: float


def classify_market_regime(
    index_prices: Sequence[float],
    thresholds: RegimeThresholds,
    *,
    vol_window: int = 30,
    ma_short_window: int = 50,
    ma_long_window: int = 200,
    dd_window: Optional[int] = None,
    trading_days: int = 252,
) -> MarketRegimeAssessment:
    """Classify equity market regime from an index price series.

    Uses trailing annualized volatility over `vol_window` returns, simple moving
    averages `MA_short` and `MA_long`, and non-negative maximum drawdown
    magnitude over `dd_window` (or full series if `None`).
    """
    if not isinstance(thresholds, RegimeThresholds):
        raise RiskValidationError("thresholds must be a RegimeThresholds instance.")

    w_vol = validate_positive_int(vol_window, field_name="vol_window", minimum=2)
    w_short = validate_positive_int(ma_short_window, field_name="ma_short_window", minimum=1)
    w_long = validate_positive_int(ma_long_window, field_name="ma_long_window", minimum=1)
    days = validate_positive_int(trading_days, field_name="trading_days", minimum=1)

    if w_short > w_long:
        raise RiskValidationError(
            f"ma_short_window ({w_short}) must be <= ma_long_window ({w_long})."
        )

    required_len = max(w_vol + 1, w_long)
    if dd_window is not None:
        w_dd = validate_positive_int(dd_window, field_name="dd_window", minimum=1)
        required_len = max(required_len, w_dd)
    else:
        w_dd = None

    validated_prices = validate_float_sequence(
        index_prices,
        field_name="index_prices",
        min_length=required_len,
        strictly_positive=True,
    )

    recent_returns = compute_simple_returns(validated_prices[-(w_vol + 1) :])
    sigma_market = compute_annualized_volatility(
        recent_returns,
        trading_days=days,
        sample=True,
    )
    ma_short = canonical_zero(sum(validated_prices[-w_short:]) / w_short)
    ma_long = canonical_zero(sum(validated_prices[-w_long:]) / w_long)
    dd_slice = validated_prices if w_dd is None else validated_prices[-w_dd:]
    dd_index = compute_max_drawdown(dd_slice)

    if dd_index >= thresholds.dd_severe or sigma_market >= thresholds.sigma_high:
        regime = EquityMarketRegime.CRISIS
    elif sigma_market >= thresholds.sigma_low or dd_index >= thresholds.dd_mild:
        regime = EquityMarketRegime.HIGH_VOL_CORRECTION
    elif ma_short >= ma_long:
        regime = EquityMarketRegime.LOW_VOL_UPTREND
    else:
        regime = EquityMarketRegime.LOW_VOL_DOWNTREND

    return MarketRegimeAssessment(
        regime=regime,
        realized_volatility=sigma_market,
        ma_short=ma_short,
        ma_long=ma_long,
        index_max_drawdown=dd_index,
    )
