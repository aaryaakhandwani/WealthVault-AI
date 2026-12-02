import math

import pytest

from src.risk import (
    RiskValidationError,
    compute_annualized_volatility,
    compute_average_recovery_days,
    compute_diversification_score,
    compute_drawdown_series,
    compute_historical_var_cvar,
    compute_max_drawdown,
    compute_sharpe_ratio,
    compute_simple_returns,
    compute_sortino_ratio,
    compute_volatility_clustering,
)


def test_simple_returns_and_annualized_volatility() -> None:
    prices = [100.0, 102.0, 99.96, 104.958]
    returns = compute_simple_returns(prices)
    assert returns == pytest.approx([0.02, -0.02, 0.05])

    vol_sample = compute_annualized_volatility(returns, trading_days=252, sample=True)
    vol_pop = compute_annualized_volatility(returns, trading_days=252, sample=False)
    assert vol_sample > vol_pop > 0.0

    zero_vol = compute_annualized_volatility([0.0, 0.0, 0.0], trading_days=252)
    assert zero_vol == 0.0
    assert not math.copysign(1.0, zero_vol) < 0.0


@pytest.mark.parametrize(
    "bad_prices",
    [
        [],
        [100.0],
        [100.0, 0.0, 105.0],
        [100.0, -10.0, 105.0],
        [True, 100.0],
        [100.0, float("nan")],
        [100.0, float("inf")],
        "100,101",
    ],
)
def test_simple_returns_rejects_invalid_inputs(bad_prices: object) -> None:
    with pytest.raises(RiskValidationError):
        compute_simple_returns(bad_prices)  # type: ignore[arg-type]


def test_drawdown_series_max_drawdown_and_recovery_days() -> None:
    # Two completed drawdowns: peak idx 1 -> recovery idx 3 (2 bars); peak idx 3 -> recovery idx 6 (3 bars)
    prices = [100.0, 120.0, 90.0, 120.0, 108.0, 114.0, 132.0]
    dd_mag = compute_drawdown_series(prices)
    dd_signed = compute_drawdown_series(prices, signed=True)

    assert dd_mag == pytest.approx([0.0, 0.0, 0.25, 0.0, 0.10, 0.05, 0.0])
    assert dd_signed == pytest.approx([0.0, 0.0, -0.25, 0.0, -0.10, -0.05, 0.0])
    assert compute_max_drawdown(prices) == pytest.approx(0.25)
    assert compute_average_recovery_days(prices) == pytest.approx(2.5)

    # Monotonically rising prices have zero drawdown and no recovery episodes
    assert compute_max_drawdown([10.0, 11.0, 12.0]) == 0.0
    assert compute_average_recovery_days([10.0, 11.0, 12.0]) is None
    # Unrecovered drawdown returns None
    assert compute_average_recovery_days([100.0, 80.0, 90.0]) is None


def test_sharpe_and_sortino_ratios() -> None:
    returns = [0.01, -0.005, 0.015, -0.002, 0.012]
    rf = [0.0001] * len(returns)

    sharpe_rf = compute_sharpe_ratio(returns, rf, trading_days=252)
    sortino_rf = compute_sortino_ratio(returns, rf, trading_days=252)
    assert sharpe_rf > 0.0
    assert sortino_rf > sharpe_rf

    with pytest.raises(RiskValidationError):
        compute_sharpe_ratio([0.01, 0.01, 0.01])

    with pytest.raises(RiskValidationError):
        compute_sortino_ratio([0.01, 0.02, 0.03])

    with pytest.raises(RiskValidationError):
        compute_sharpe_ratio([0.01, -0.01], [0.0])


def test_historical_var_cvar_properties() -> None:
    returns = [-0.10, -0.05, -0.02, 0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.07]
    result = compute_historical_var_cvar(returns, confidence_level=0.90)

    # At n=10, alpha=0.10 -> position=0.9 -> -0.10 + 0.9*(-0.05 - (-0.10)) = -0.055
    assert result.var_return == pytest.approx(-0.055)
    assert result.var_loss == pytest.approx(0.055)
    assert result.tail_sample_count == 1
    assert result.cvar_return == pytest.approx(-0.10)
    assert result.cvar_loss == pytest.approx(0.10)
    assert result.cvar_loss >= result.var_loss

    single = compute_historical_var_cvar([-0.04], confidence_level=0.95)
    assert single.var_loss == pytest.approx(0.04)
    assert single.cvar_loss == pytest.approx(0.04)
    assert single.tail_sample_count == 1

    for bad_conf in (0.0, 1.0, -0.5, 1.2, float("nan"), True):
        with pytest.raises(RiskValidationError):
            compute_historical_var_cvar(returns, confidence_level=bad_conf)  # type: ignore[arg-type]


def test_volatility_clustering() -> None:
    # Calm block followed by turbulent block exhibits positive squared-return persistence
    clustered = [0.001, -0.001, 0.002, -0.001, 0.05, -0.06, 0.055, -0.045, 0.06, -0.05]
    corr = compute_volatility_clustering(clustered)
    assert 0.3 < corr <= 1.0

    # Constant magnitude alternating returns produce constant r_t^2 -> invalid
    with pytest.raises(RiskValidationError):
        compute_volatility_clustering([0.02, -0.02, 0.02, -0.02])


def test_diversification_score() -> None:
    weights = [0.5, 0.5]

    perfect_corr = compute_diversification_score(weights, [[1.0, 1.0], [1.0, 1.0]])
    assert perfect_corr == pytest.approx(0.0)

    uncorrelated = compute_diversification_score(weights, [[1.0, 0.0], [0.0, 1.0]])
    assert uncorrelated == pytest.approx(0.5)

    neg_corr = compute_diversification_score(weights, [[1.0, -0.5], [-0.5, 1.0]])
    assert neg_corr == pytest.approx(0.75)

    with pytest.raises(RiskValidationError):
        compute_diversification_score([0.6, 0.6], [[1.0, 0.0], [0.0, 1.0]])

    with pytest.raises(RiskValidationError):
        compute_diversification_score([0.5, 0.5], [[1.0, 0.2], [0.5, 1.0]])

    with pytest.raises(RiskValidationError):
        compute_diversification_score([0.5, 0.5], [[0.9, 0.0], [0.0, 1.0]])

    # Rank-1 singular PSD matrix is valid (all assets perfectly collinear)
    assert compute_diversification_score([0.5, 0.5], [[1.0, 1.0], [1.0, 1.0]]) == pytest.approx(0.0)

    # Symmetric unit-diagonal matrix in [-1, 1] that fails PSD must be rejected
    non_psd = [
        [1.0, 0.9, -0.9],
        [0.9, 1.0, 0.9],
        [-0.9, 0.9, 1.0],
    ]
    with pytest.raises(RiskValidationError, match="positive semi-definite"):
        compute_diversification_score([0.4, 0.3, 0.3], non_psd)

    # Non-iterable inputs raise RiskValidationError rather than TypeError
    with pytest.raises(RiskValidationError):
        compute_annualized_volatility(123)  # type: ignore[arg-type]
    with pytest.raises(RiskValidationError):
        compute_diversification_score([1.0], "1")  # type: ignore[arg-type]
