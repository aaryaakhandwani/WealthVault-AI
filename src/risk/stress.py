"""Historical crash-window evaluation and portfolio shock stress testing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

from src.risk._validation import (
    canonical_zero,
    validate_finite_number,
    validate_float_sequence,
    validate_non_empty_string_key,
    validate_positive_int,
)
from src.risk.exceptions import RiskValidationError


@dataclass(frozen=True)
class CrashWindowOutcome:
    """Cumulative asset vs benchmark return for a single crash window."""

    start_index: int
    end_index: int
    asset_return: float
    benchmark_return: float
    excess_return: float


@dataclass(frozen=True)
class StressScenarioResult:
    """Portfolio-level valuation outcome under instantaneous return shocks."""

    pre_stress_value: float
    post_stress_value: float
    pnl_amount: float
    portfolio_return: float
    portfolio_drawdown: float
    stressed_asset_values: dict[str, float]


def _compound_return(period_returns: Sequence[float], *, label: str) -> float:
    total = 1.0
    for idx, ret in enumerate(period_returns):
        if ret < -1.0:
            raise RiskValidationError(
                f"{label}[{idx}] cannot be < -1.0 (-100%), got {ret}."
            )
        total *= 1.0 + ret
    return canonical_zero(total - 1.0)


def evaluate_crash_windows(
    asset_returns: Sequence[float],
    benchmark_returns: Sequence[float],
    windows: Sequence[tuple[int, int]],
    *,
    window_weights: Optional[Sequence[float]] = None,
) -> tuple[float, list[CrashWindowOutcome]]:
    """Evaluate historical crash-window cumulative and excess returns.

    Windows are `[start_index, end_index)` slices aligned with Section 11.2 of
    the mutual funds specification (`ExcessCrash_w = CrashRet_i,w - CrashRet_bench,w`).
    Returns `(weighted_mean_excess, outcomes)`.
    """
    validated_asset = validate_float_sequence(
        asset_returns,
        field_name="asset_returns",
        min_length=1,
    )
    validated_bench = validate_float_sequence(
        benchmark_returns,
        field_name="benchmark_returns",
        min_length=1,
    )
    if len(validated_asset) != len(validated_bench):
        raise RiskValidationError(
            "asset_returns and benchmark_returns must have equal length "
            f"({len(validated_asset)} != {len(validated_bench)})."
        )
    if isinstance(windows, (str, bytes)) or not isinstance(windows, Sequence):
        raise RiskValidationError("windows must be a sequence of (start, end) tuples.")
    if not windows:
        raise RiskValidationError("windows must contain at least one (start, end) tuple.")

    series_len = len(validated_asset)
    outcomes: list[CrashWindowOutcome] = []
    for idx, window in enumerate(windows):
        if isinstance(window, (str, bytes)) or not isinstance(window, Sequence) or len(window) != 2:
            raise RiskValidationError(f"windows[{idx}] must be a (start, end) pair.")
        start = validate_positive_int(window[0], field_name=f"windows[{idx}][0]", minimum=0)
        end = validate_positive_int(window[1], field_name=f"windows[{idx}][1]", minimum=1)
        if start >= end or end > series_len:
            raise RiskValidationError(
                f"windows[{idx}] ({start}, {end}) must satisfy 0 <= start < end <= {series_len}."
            )
        asset_cum = _compound_return(
            validated_asset[start:end],
            label=f"asset_returns[{start}:{end}]",
        )
        bench_cum = _compound_return(
            validated_bench[start:end],
            label=f"benchmark_returns[{start}:{end}]",
        )
        outcomes.append(
            CrashWindowOutcome(
                start_index=start,
                end_index=end,
                asset_return=asset_cum,
                benchmark_return=bench_cum,
                excess_return=canonical_zero(asset_cum - bench_cum),
            )
        )

    if window_weights is None:
        weights = [1.0 / len(outcomes)] * len(outcomes)
    else:
        weights = validate_float_sequence(
            window_weights,
            field_name="window_weights",
            min_length=len(outcomes),
            non_negative=True,
        )
        if len(weights) != len(outcomes):
            raise RiskValidationError(
                f"window_weights length ({len(weights)}) must match windows ({len(outcomes)})."
            )
        total_w = sum(weights)
        if total_w <= 0.0:
            raise RiskValidationError("window_weights must sum to a positive value.")
        weights = [w / total_w for w in weights]

    mean_excess = canonical_zero(
        sum(w * item.excess_return for w, item in zip(weights, outcomes))
    )
    return mean_excess, outcomes


def apply_portfolio_stress_shocks(
    asset_values: Mapping[str, float],
    shock_fractions: Mapping[str, float],
) -> StressScenarioResult:
    """Apply per-asset decimal return shocks (`-1.0 <= shock`) to holdings.

    Unlisted assets in `shock_fractions` default to a `0.0` shock.
    """
    if not isinstance(asset_values, Mapping) or not asset_values:
        raise RiskValidationError("asset_values must be a non-empty mapping.")
    if not isinstance(shock_fractions, Mapping):
        raise RiskValidationError("shock_fractions must be a mapping.")

    validated_shocks: dict[str, float] = {}
    for shock_asset, raw_shock in shock_fractions.items():
        key = validate_non_empty_string_key(shock_asset, container_name="shock_fractions")
        shock = validate_finite_number(
            raw_shock,
            field_name=f"shock_fractions[{key!r}]",
        )
        if shock < -1.0:
            raise RiskValidationError(
                f"shock_fractions[{key!r}] cannot be < -1.0, got {shock}."
            )
        validated_shocks[key] = shock

    pre_total = 0.0
    post_total = 0.0
    stressed_values: dict[str, float] = {}

    for raw_asset_id, raw_value in asset_values.items():
        asset_id = validate_non_empty_string_key(raw_asset_id, container_name="asset_values")
        value = validate_finite_number(raw_value, field_name=f"asset_values[{asset_id!r}]")
        if value < 0.0:
            raise RiskValidationError(
                f"asset_values[{asset_id!r}] must be >= 0, got {value}."
            )
        shock = validated_shocks.get(asset_id, 0.0)
        post_val = canonical_zero(value * (1.0 + shock))
        stressed_values[asset_id] = post_val
        pre_total += value
        post_total += post_val

    if pre_total <= 0.0:
        raise RiskValidationError("Total pre-stress portfolio value must be > 0.")

    pre_total = canonical_zero(pre_total)
    post_total = canonical_zero(post_total)
    pnl = canonical_zero(post_total - pre_total)
    portfolio_return = canonical_zero(pnl / pre_total)
    drawdown = canonical_zero(max(0.0, (pre_total - post_total) / pre_total))

    return StressScenarioResult(
        pre_stress_value=pre_total,
        post_stress_value=post_total,
        pnl_amount=pnl,
        portfolio_return=portfolio_return,
        portfolio_drawdown=drawdown,
        stressed_asset_values=stressed_values,
    )
