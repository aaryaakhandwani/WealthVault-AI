"""Core quantitative risk, drawdown, tail-risk, and diversification metrics."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from src.risk._validation import (
    canonical_zero,
    validate_finite_number,
    validate_float_sequence,
    validate_positive_int,
)
from src.risk.exceptions import RiskValidationError

_SYMMETRY_TOLERANCE = 1e-9
_WEIGHT_SUM_TOLERANCE = 1e-6


@dataclass(frozen=True)
class HistoricalVaRResult:
    """Empirical historical Value-at-Risk and Conditional Value-at-Risk summary."""

    confidence_level: float
    var_return: float
    var_loss: float
    cvar_return: float
    cvar_loss: float
    tail_sample_count: int


def compute_simple_returns(prices: Sequence[float]) -> list[float]:
    """Compute period-over-period simple returns `(P_t - P_{t-1}) / P_{t-1}`."""
    validated = validate_float_sequence(
        prices,
        field_name="prices",
        min_length=2,
        strictly_positive=True,
    )
    return [
        canonical_zero((curr - prev) / prev)
        for prev, curr in zip(validated[:-1], validated[1:])
    ]


def compute_annualized_volatility(
    returns: Sequence[float],
    *,
    trading_days: int = 252,
    sample: bool = True,
) -> float:
    """Compute annualized return volatility `sqrt(trading_days) * SD(returns)`."""
    min_len = 2 if sample else 1
    validated = validate_float_sequence(returns, field_name="returns", min_length=min_len)
    days = validate_positive_int(trading_days, field_name="trading_days", minimum=1)

    mean_ret = sum(validated) / len(validated)
    denom = len(validated) - 1 if sample else len(validated)
    variance = sum((r - mean_ret) ** 2 for r in validated) / denom
    return canonical_zero(math.sqrt(days * variance))


def compute_drawdown_series(
    prices: Sequence[float],
    *,
    signed: bool = False,
) -> list[float]:
    """Compute drawdown series from a strictly positive price/NAV series.

    By default returns non-negative drawdown magnitudes `(peak - price) / peak`
    in `[0.0, 1.0]` aligned with DEC-J01. When `signed=True`, returns signed
    non-positive values `(price - peak) / peak` in `[-1.0, 0.0]`.
    """
    validated = validate_float_sequence(
        prices,
        field_name="prices",
        min_length=1,
        strictly_positive=True,
    )
    running_peak = validated[0]
    series: list[float] = []
    for price in validated:
        if price > running_peak:
            running_peak = price
        magnitude = (running_peak - price) / running_peak
        value = -magnitude if signed else magnitude
        series.append(canonical_zero(value))
    return series


def compute_max_drawdown(prices: Sequence[float]) -> float:
    """Compute maximum drawdown magnitude in `[0.0, 1.0]`."""
    return max(compute_drawdown_series(prices, signed=False))


def compute_average_recovery_days(prices: Sequence[float]) -> Optional[float]:
    """Compute average bars from drawdown peak to full recovery (`P_t >= peak`).

    Returns `None` when no drawdown occurred or no drawdown episode recovered
    before the end of the price series.
    """
    validated = validate_float_sequence(
        prices,
        field_name="prices",
        min_length=1,
        strictly_positive=True,
    )
    peak_price = validated[0]
    peak_index = 0
    in_drawdown = False
    completed_durations: list[int] = []

    for idx in range(1, len(validated)):
        price = validated[idx]
        if in_drawdown:
            if price >= peak_price:
                completed_durations.append(idx - peak_index)
                peak_price = price
                peak_index = idx
                in_drawdown = False
        else:
            if price >= peak_price:
                peak_price = price
                peak_index = idx
            else:
                in_drawdown = True

    if not completed_durations:
        return None
    return canonical_zero(sum(completed_durations) / len(completed_durations))


def _resolve_excess_returns(
    returns: Sequence[float],
    risk_free_returns: Optional[Sequence[float]],
    *,
    min_length: int,
) -> list[float]:
    validated_returns = validate_float_sequence(
        returns,
        field_name="returns",
        min_length=min_length,
    )
    if risk_free_returns is None:
        return validated_returns
    validated_rf = validate_float_sequence(
        risk_free_returns,
        field_name="risk_free_returns",
        min_length=min_length,
    )
    if len(validated_rf) != len(validated_returns):
        raise RiskValidationError(
            "risk_free_returns length must match returns length "
            f"({len(validated_rf)} != {len(validated_returns)})."
        )
    return [canonical_zero(r - rf) for r, rf in zip(validated_returns, validated_rf)]


def compute_sharpe_ratio(
    returns: Sequence[float],
    risk_free_returns: Optional[Sequence[float]] = None,
    *,
    trading_days: int = 252,
) -> float:
    """Compute annualized Sharpe ratio `sqrt(trading_days) * mean(excess) / SD(excess)`."""
    excess = _resolve_excess_returns(returns, risk_free_returns, min_length=2)
    days = validate_positive_int(trading_days, field_name="trading_days", minimum=1)

    mean_excess = sum(excess) / len(excess)
    variance = sum((val - mean_excess) ** 2 for val in excess) / (len(excess) - 1)
    if variance == 0.0:
        raise RiskValidationError(
            "Excess returns must have non-zero variance to compute Sharpe ratio."
        )
    return canonical_zero(math.sqrt(days) * mean_excess / math.sqrt(variance))


def compute_sortino_ratio(
    returns: Sequence[float],
    risk_free_returns: Optional[Sequence[float]] = None,
    *,
    trading_days: int = 252,
) -> float:
    """Compute annualized Sortino ratio using target downside deviation."""
    excess = _resolve_excess_returns(returns, risk_free_returns, min_length=1)
    days = validate_positive_int(trading_days, field_name="trading_days", minimum=1)

    mean_excess = sum(excess) / len(excess)
    downside_sq_sum = sum(min(0.0, val) ** 2 for val in excess)
    downside_variance = downside_sq_sum / len(excess)
    if downside_variance == 0.0:
        raise RiskValidationError(
            "Excess returns must contain at least one negative period to compute Sortino ratio."
        )
    return canonical_zero(math.sqrt(days) * mean_excess / math.sqrt(downside_variance))


def compute_historical_var_cvar(
    returns: Sequence[float],
    *,
    confidence_level: float = 0.95,
) -> HistoricalVaRResult:
    """Compute historical left-tail VaR and CVaR (Expected Shortfall)."""
    validated = validate_float_sequence(returns, field_name="returns", min_length=1)
    conf = validate_finite_number(confidence_level, field_name="confidence_level")
    if conf <= 0.0 or conf >= 1.0:
        raise RiskValidationError(
            f"confidence_level must lie strictly in (0, 1), got {conf}."
        )

    sorted_returns = sorted(validated)
    alpha = 1.0 - conf
    position = (len(sorted_returns) - 1) * alpha
    lower_idx = math.floor(position)
    upper_idx = math.ceil(position)
    fraction = position - lower_idx
    var_return = canonical_zero(
        sorted_returns[lower_idx]
        + fraction * (sorted_returns[upper_idx] - sorted_returns[lower_idx])
    )

    tail = [val for val in sorted_returns if val <= var_return] or [sorted_returns[0]]
    cvar_return = canonical_zero(sum(tail) / len(tail))
    return HistoricalVaRResult(
        confidence_level=conf,
        var_return=var_return,
        var_loss=canonical_zero(-var_return),
        cvar_return=cvar_return,
        cvar_loss=canonical_zero(-cvar_return),
        tail_sample_count=len(tail),
    )


def compute_volatility_clustering(returns: Sequence[float]) -> float:
    """Compute lag-1 autocorrelation of squared returns `Corr(R_t^2, R_{t-1}^2)`."""
    validated = validate_float_sequence(returns, field_name="returns", min_length=3)
    squared = [r * r for r in validated]
    prev_sq = squared[:-1]
    curr_sq = squared[1:]

    mean_prev = sum(prev_sq) / len(prev_sq)
    mean_curr = sum(curr_sq) / len(curr_sq)
    cov = sum((x - mean_prev) * (y - mean_curr) for x, y in zip(prev_sq, curr_sq))
    var_prev = sum((x - mean_prev) ** 2 for x in prev_sq)
    var_curr = sum((y - mean_curr) ** 2 for y in curr_sq)
    if var_prev == 0.0 or var_curr == 0.0:
        raise RiskValidationError(
            "Squared returns must vary across lagged windows to compute volatility clustering."
        )
    return canonical_zero(cov / math.sqrt(var_prev * var_curr))


def _validate_positive_semidefinite(matrix: list[list[float]]) -> None:
    """Verify a symmetric matrix is positive semi-definite via pivoted LDL^T."""
    n = len(matrix)
    work = [row[:] for row in matrix]
    for k in range(n):
        diag_values = [work[idx][idx] for idx in range(k, n)]
        pivot_offset = max(range(len(diag_values)), key=lambda idx: diag_values[idx])
        pivot_idx = k + pivot_offset
        pivot = work[pivot_idx][pivot_idx]
        if pivot < -_SYMMETRY_TOLERANCE:
            raise RiskValidationError("correlation_matrix must be positive semi-definite.")
        if pivot_idx != k:
            work[k], work[pivot_idx] = work[pivot_idx], work[k]
            for row in work:
                row[k], row[pivot_idx] = row[pivot_idx], row[k]
        if pivot <= _SYMMETRY_TOLERANCE:
            # Semi-definite rank boundary: ensure remaining submatrix has no negative diagonals or non-zero couplings.
            for i in range(k, n):
                if work[i][i] < -_SYMMETRY_TOLERANCE:
                    raise RiskValidationError("correlation_matrix must be positive semi-definite.")
                if abs(work[k][i]) > math.sqrt(_SYMMETRY_TOLERANCE):
                    raise RiskValidationError("correlation_matrix must be positive semi-definite.")
            continue
        for i in range(k + 1, n):
            factor = work[i][k] / pivot
            for j in range(i, n):
                updated = work[i][j] - factor * work[k][j]
                work[i][j] = updated
                work[j][i] = updated


def compute_diversification_score(
    weights: Sequence[float],
    correlation_matrix: Sequence[Sequence[float]],
) -> float:
    """Compute portfolio diversification score `1 - sum_i sum_j w_i w_j rho_ij`."""
    validated_weights = validate_float_sequence(
        weights,
        field_name="weights",
        min_length=1,
        non_negative=True,
    )
    n = len(validated_weights)
    weight_sum = sum(validated_weights)
    if abs(weight_sum - 1.0) > _WEIGHT_SUM_TOLERANCE:
        raise RiskValidationError(
            f"weights must sum to 1.0 within {_WEIGHT_SUM_TOLERANCE}, got {weight_sum}."
        )

    if isinstance(correlation_matrix, (str, bytes)) or not isinstance(correlation_matrix, Iterable):
        raise RiskValidationError(
            "correlation_matrix must be a 2D sequence matching weights."
        )
    raw_rows = list(correlation_matrix)
    if len(raw_rows) != n:
        raise RiskValidationError(
            f"correlation_matrix row count ({len(raw_rows)}) must match weights ({n})."
        )

    matrix: list[list[float]] = []
    for row_idx, row in enumerate(raw_rows):
        validated_row = validate_float_sequence(
            row,
            field_name=f"correlation_matrix[{row_idx}]",
            min_length=n,
        )
        if len(validated_row) != n:
            raise RiskValidationError(
                f"correlation_matrix[{row_idx}] length ({len(validated_row)}) must match {n}."
            )
        for col_idx, val in enumerate(validated_row):
            if val < -1.0 or val > 1.0:
                raise RiskValidationError(
                    f"correlation_matrix[{row_idx}][{col_idx}] must lie in [-1, 1], got {val}."
                )
        matrix.append(validated_row)

    for i in range(n):
        if abs(matrix[i][i] - 1.0) > _SYMMETRY_TOLERANCE:
            raise RiskValidationError(
                f"correlation_matrix diagonal [{i}][{i}] must equal 1.0, got {matrix[i][i]}."
            )
        for j in range(i + 1, n):
            if abs(matrix[i][j] - matrix[j][i]) > _SYMMETRY_TOLERANCE:
                raise RiskValidationError(
                    f"correlation_matrix must be symmetric: [{i}][{j}]={matrix[i][j]} != "
                    f"[{j}][{i}]={matrix[j][i]}."
                )

    _validate_positive_semidefinite(matrix)

    weighted_corr = sum(
        validated_weights[i] * validated_weights[j] * matrix[i][j]
        for i in range(n)
        for j in range(n)
    )
    return canonical_zero(min(1.0, max(0.0, 1.0 - weighted_corr)))
