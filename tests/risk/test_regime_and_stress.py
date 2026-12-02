import pytest

from src.risk import (
    EquityMarketRegime,
    RegimeThresholds,
    RiskValidationError,
    apply_portfolio_stress_shocks,
    classify_market_regime,
    compute_annualized_volatility,
    compute_historical_var_cvar,
    compute_simple_returns,
    evaluate_crash_windows,
)

THRESHOLDS = RegimeThresholds(
    sigma_low=0.15,
    sigma_high=0.35,
    dd_mild=0.08,
    dd_severe=0.20,
)


def test_regime_thresholds_validation() -> None:
    with pytest.raises(RiskValidationError):
        RegimeThresholds(sigma_low=-0.01, sigma_high=0.30, dd_mild=0.05, dd_severe=0.20)
    with pytest.raises(RiskValidationError):
        RegimeThresholds(sigma_low=0.40, sigma_high=0.30, dd_mild=0.05, dd_severe=0.20)
    with pytest.raises(RiskValidationError):
        RegimeThresholds(sigma_low=0.15, sigma_high=0.30, dd_mild=0.25, dd_severe=0.20)
    with pytest.raises(RiskValidationError):
        RegimeThresholds(sigma_low=0.15, sigma_high=0.30, dd_mild=0.05, dd_severe=1.10)
    with pytest.raises(RiskValidationError):
        RegimeThresholds(sigma_low=True, sigma_high=0.30, dd_mild=0.05, dd_severe=0.20)  # type: ignore[arg-type]


def test_classify_market_regime_across_all_four_regimes() -> None:
    # 1. LowVol-UpTrend: steady daily climb
    uptrend_prices = [100.0 * (1.001 ** i) for i in range(12)]
    up_res = classify_market_regime(
        uptrend_prices,
        THRESHOLDS,
        vol_window=4,
        ma_short_window=3,
        ma_long_window=8,
    )
    assert up_res.regime == EquityMarketRegime.LOW_VOL_UPTREND
    assert up_res.ma_short > up_res.ma_long
    assert up_res.index_max_drawdown == 0.0

    # 2. LowVol-DownTrend: gentle, orderly decline (<8% dd_mild, low vol)
    downtrend_prices = [100.0 * (0.996 ** i) for i in range(12)]
    down_res = classify_market_regime(
        downtrend_prices,
        THRESHOLDS,
        vol_window=4,
        ma_short_window=3,
        ma_long_window=8,
    )
    assert down_res.regime == EquityMarketRegime.LOW_VOL_DOWNTREND
    assert down_res.ma_short < down_res.ma_long
    assert down_res.index_max_drawdown < THRESHOLDS.dd_mild

    # 3. HighVol-Correction: ~12% pullback (between dd_mild=0.08 and dd_severe=0.20)
    correction_prices = [100.0, 102.0, 104.0, 105.0, 100.0, 96.0, 93.0, 92.4, 93.0, 94.0]
    corr_res = classify_market_regime(
        correction_prices,
        THRESHOLDS,
        vol_window=4,
        ma_short_window=3,
        ma_long_window=6,
    )
    assert corr_res.regime == EquityMarketRegime.HIGH_VOL_CORRECTION
    assert corr_res.index_max_drawdown >= THRESHOLDS.dd_mild

    # 4. Crisis: >20% drawdown triggers Crisis even over recent prices
    crisis_prices = [100.0, 102.0, 95.0, 88.0, 82.0, 78.0, 79.0, 80.0]
    crisis_res = classify_market_regime(
        crisis_prices,
        THRESHOLDS,
        vol_window=4,
        ma_short_window=3,
        ma_long_window=6,
    )
    assert crisis_res.regime == EquityMarketRegime.CRISIS
    assert crisis_res.index_max_drawdown >= THRESHOLDS.dd_severe


def test_classify_market_regime_rejects_short_series_or_bad_windows() -> None:
    with pytest.raises(RiskValidationError):
        classify_market_regime(
            [100.0, 101.0, 102.0],
            THRESHOLDS,
            vol_window=4,
            ma_short_window=2,
            ma_long_window=4,
        )
    with pytest.raises(RiskValidationError):
        classify_market_regime(
            [100.0] * 10,
            THRESHOLDS,
            vol_window=3,
            ma_short_window=6,
            ma_long_window=4,
        )


def test_evaluate_crash_windows() -> None:
    asset_r = [0.01, -0.05, -0.04, 0.02, -0.10, 0.03]
    bench_r = [0.01, -0.08, -0.06, 0.01, -0.15, 0.02]

    mean_excess, outcomes = evaluate_crash_windows(
        asset_r,
        bench_r,
        windows=[(1, 3), (4, 5)],
        window_weights=[0.25, 0.75],
    )
    assert len(outcomes) == 2
    assert outcomes[0].asset_return == pytest.approx((0.95 * 0.96) - 1.0)
    assert outcomes[0].benchmark_return == pytest.approx((0.92 * 0.94) - 1.0)
    assert outcomes[1].excess_return == pytest.approx(0.05)

    expected_weighted = 0.25 * outcomes[0].excess_return + 0.75 * outcomes[1].excess_return
    assert mean_excess == pytest.approx(expected_weighted)

    with pytest.raises(RiskValidationError):
        evaluate_crash_windows(asset_r, bench_r, windows=[(2, 2)])
    with pytest.raises(RiskValidationError):
        evaluate_crash_windows(asset_r, bench_r, windows=[(0, 99)])
    with pytest.raises(RiskValidationError):
        evaluate_crash_windows(asset_r, [-1.2, 0.0, 0.0, 0.0, 0.0, 0.0], windows=[(0, 2)])


def test_apply_portfolio_stress_shocks() -> None:
    result = apply_portfolio_stress_shocks(
        asset_values={"EQUITY": 600_000.0, "DEBT": 300_000.0, "CASH": 100_000.0},
        shock_fractions={"EQUITY": -0.30, "DEBT": 0.02},
    )
    assert result.pre_stress_value == pytest.approx(1_000_000.0)
    assert result.stressed_asset_values["EQUITY"] == pytest.approx(420_000.0)
    assert result.stressed_asset_values["DEBT"] == pytest.approx(306_000.0)
    assert result.stressed_asset_values["CASH"] == pytest.approx(100_000.0)
    assert result.post_stress_value == pytest.approx(826_000.0)
    assert result.pnl_amount == pytest.approx(-174_000.0)
    assert result.portfolio_return == pytest.approx(-0.174)
    assert result.portfolio_drawdown == pytest.approx(0.174)

    with pytest.raises(RiskValidationError):
        apply_portfolio_stress_shocks({"EQUITY": 100.0}, {"EQUITY": -1.05})
    with pytest.raises(RiskValidationError):
        apply_portfolio_stress_shocks({"EQUITY": -100.0}, {"EQUITY": -0.10})
    with pytest.raises(RiskValidationError):
        apply_portfolio_stress_shocks({}, {})
    with pytest.raises(RiskValidationError):
        apply_portfolio_stress_shocks({"EQUITY": 100.0}, {"UNKNOWN": -1.5})
    with pytest.raises(RiskValidationError):
        apply_portfolio_stress_shocks({"EQUITY": 100.0}, None)  # type: ignore[arg-type]
    with pytest.raises(RiskValidationError):
        evaluate_crash_windows([0.01, -0.02], [0.01, -0.02], windows=[123])  # type: ignore[list-item]


def test_end_to_end_risk_pipeline_integration() -> None:
    prices = [100.0, 102.0, 103.5, 99.0, 94.0, 96.0, 98.0, 101.0, 104.0, 106.0]
    returns = compute_simple_returns(prices)
    ann_vol = compute_annualized_volatility(returns)
    tail = compute_historical_var_cvar(returns, confidence_level=0.90)
    regime = classify_market_regime(
        prices,
        THRESHOLDS,
        vol_window=4,
        ma_short_window=3,
        ma_long_window=6,
    )
    excess, _ = evaluate_crash_windows(
        returns,
        [r - 0.01 for r in returns],
        windows=[(2, 5)],
    )

    assert ann_vol > 0.0
    assert tail.cvar_loss >= tail.var_loss > 0.0
    assert regime.regime in set(EquityMarketRegime)
    assert excess > 0.0
