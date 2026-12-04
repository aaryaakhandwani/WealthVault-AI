from datetime import date

import pytest
from pydantic import ValidationError

from src.financial.enums import ValidityStatus
from src.recommendations import (
    GoldDecisionRequest,
    GoldForwardInput,
    GoldMacroInput,
    GoldModelQualityInput,
    GoldRecommendationAction,
    GoldRiskInput,
    GoldTechnicalInput,
    GoldWeightConfig,
    MacdSignal,
    MacroRiskRegime,
    RealRateRegime,
    RsiSignal,
    TrendDirection,
    evaluate_gold_recommendation,
)


def _baseline_request(
    *,
    expected_change_pct: float = 10.0,
    volatility_score: float = 0.0,
    max_drawdown_1y: float = 0.05,
    crash_ret_seq: list[float] | None = None,
    tail_corr: float = -0.5,
    trend: TrendDirection = TrendDirection.UPTREND,
    rsi: RsiSignal = RsiSignal.OVERSOLD,
    macd: MacdSignal = MacdSignal.BULLISH,
    real_rate: RealRateRegime = RealRateRegime.NEGATIVE,
    risk_regime: MacroRiskRegime = MacroRiskRegime.RISK_OFF,
    mape: float = 0.0,
    coverage_years: float = 10.0,
    regime_match_score: float | None = 1.0,
) -> GoldDecisionRequest:
    returns_3y = crash_ret_seq if crash_ret_seq is not None else [0.001] * 252
    return GoldDecisionRequest(
        evaluation_date=date(2026, 5, 1),
        forward=GoldForwardInput(
            expected_change_pct=expected_change_pct,
            current_price=2_000.0,
        ),
        risk=GoldRiskInput(
            volatility_score=volatility_score,
            max_drawdown_1y=max_drawdown_1y,
            gold_daily_returns_3y=returns_3y,
            tail_corr_gold_equity=tail_corr,
        ),
        technical=GoldTechnicalInput(
            trend=trend,
            rsi_signal=rsi,
            macd_signal=macd,
        ),
        macro=GoldMacroInput(
            real_rate_regime=real_rate,
            risk_regime=risk_regime,
        ),
        model_quality=GoldModelQualityInput(
            mape=mape,
            error_series=[0.0, 0.0, 0.0],
            coverage_years=coverage_years,
            regime_match_score=regime_match_score,
        ),
    )


def test_perfect_inputs_produce_strong_buy_and_exact_blocks() -> None:
    req = _baseline_request()
    res = evaluate_gold_recommendation(req)

    assert res.overall_status == ValidityStatus.VALID
    assert res.blocks.forward_composite.value == pytest.approx(1.0)
    assert res.blocks.risk_composite.value == pytest.approx(1.0)
    assert res.blocks.technical_composite.value == pytest.approx(1.0)
    assert res.blocks.hedge_score.value == pytest.approx(1.0)
    assert res.blocks.macro_composite.value == pytest.approx(1.0)
    assert res.blocks.model_composite.value == pytest.approx(1.0)
    assert res.pre_decision_score == pytest.approx(1.0)
    assert res.confidence == pytest.approx(1.0)
    assert res.confidence_multiplier == pytest.approx(1.0)
    assert res.decision_score == pytest.approx(1.0)
    assert res.recommendation == GoldRecommendationAction.STRONG_BUY


def test_bearish_low_confidence_dampening_and_action_bands() -> None:
    # Worst values across blocks with confidence = 0.0 -> Pre = 0.0, Decision = 0.0 -> STRONG_SELL
    bearish_req = _baseline_request(
        expected_change_pct=-15.0,  # clamps to -10% -> Forward = 0.0
        volatility_score=1.0,       # GoodVol = 0.0, Stab = 0.0
        max_drawdown_1y=0.35,       # clamps to 30% -> DDScore = 0.0
        crash_ret_seq=[-0.12] * 252,  # CrashScore = 0.0
        tail_corr=0.90,             # TailCorrScore = 0.0
        trend=TrendDirection.UPTREND,
        rsi=RsiSignal.OVERBOUGHT,   # contradicts uptrend -> 0.0
        macd=MacdSignal.BEARISH,    # contradicts uptrend -> 0.0
        real_rate=RealRateRegime.HIGH,     # 0.0
        risk_regime=MacroRiskRegime.RISK_ON,  # 0.4 -> Hedge = 0.4/3, Macro = 0.08
        mape=120.0,                 # Acc = 0.0
        coverage_years=2.0,         # Cov = 0.0
        regime_match_score=0.0,
    )
    bearish_req.model_quality.error_series = [100.0, -100.0, 200.0]
    res = evaluate_gold_recommendation(bearish_req)
    assert res.blocks.forward_composite.value == pytest.approx(0.0)
    assert res.blocks.risk_composite.value == pytest.approx(0.0)
    assert res.blocks.technical_composite.value == pytest.approx(0.0)
    assert res.blocks.hedge_score.value == pytest.approx(0.4 / 3.0)
    assert res.blocks.macro_composite.value == pytest.approx(0.6 * (0.4 / 3.0))
    assert res.decision_score is not None and res.decision_score < 0.20
    assert res.recommendation == GoldRecommendationAction.STRONG_SELL

    # Moderate neutral setup with medium confidence -> HOLD
    hold_req = _baseline_request(
        expected_change_pct=0.0,    # Forward = 0.5
        volatility_score=0.4,       # GoodVol = 0.6
        max_drawdown_1y=0.175,      # midpoint of [0.05, 0.30] -> DDScore = 0.5
        crash_ret_seq=[-0.05] * 252,  # CrashScore = 0.5
        tail_corr=0.15,             # midpoint of [-0.5, 0.8] -> 0.5
        trend=TrendDirection.STABLE,
        real_rate=RealRateRegime.NEUTRAL,
        risk_regime=MacroRiskRegime.TRANSITION,
        mape=15.0,
        coverage_years=6.5,
        regime_match_score=0.5,
    )
    hold_res = evaluate_gold_recommendation(hold_req)
    assert hold_res.recommendation == GoldRecommendationAction.HOLD


def test_risk_and_regime_match_computed_from_series_and_frequencies() -> None:
    gold_prices = [100.0] * 10 + [85.0, 90.0, 95.0]  # MaxDD = 0.15 (<252 -> LOW_CONFIDENCE)
    # 30 paired days; 3 worst equity days (indices -3, -2, -1) with negative equity/positive gold
    eq_rets = [0.005] * 27 + [-0.04, -0.06, -0.08]
    gold_rets = [0.001] * 27 + [0.02, 0.03, 0.04]

    req = GoldDecisionRequest(
        evaluation_date=date(2026, 5, 1),
        forward=GoldForwardInput(current_price=100.0, predicted_price_30d=105.0),  # +5% -> Fwd = 0.75
        risk=GoldRiskInput(
            volatility_score=0.25,
            gold_close_prices_1y=gold_prices,
            gold_daily_returns_3y=gold_rets,
            equity_daily_returns_3y=eq_rets,
        ),
        technical=GoldTechnicalInput(
            trend=TrendDirection.DOWNTREND,
            rsi_signal=RsiSignal.OVERBOUGHT,  # agrees with downtrend (+1.0)
            macd_signal=MacdSignal.BEARISH,    # agrees with downtrend (+1.0)
        ),
        macro=GoldMacroInput(
            real_rate_regime=RealRateRegime.LOW,
            risk_regime=MacroRiskRegime.TRANSITION,
        ),
        model_quality=GoldModelQualityInput(
            mape=5.0,
            error_series=[-0.5, 0.5, 0.0],
            coverage_years=8.0,
            training_regime_counts={"LOW|TRANSITION": 30, "HIGH|RISK_ON": 10, "NEGATIVE|RISK_OFF": 60},
            current_macro_regime_key="LOW|TRANSITION",  # (0.3 - 0.1) / (0.6 - 0.1) = 0.4
        ),
    )
    res = evaluate_gold_recommendation(req)
    assert res.overall_status == ValidityStatus.LOW_CONFIDENCE
    assert res.blocks.forward_composite.value == pytest.approx(0.75)
    assert res.blocks.technical_composite.value == pytest.approx(1.0)
    # Equity tail correlation with positively-moving gold is -1.0 -> clamped to TC_BEST=-0.5 -> TailCorrScore=1.0
    assert res.blocks.sub_scores["TailCorrScore_gold"].value == pytest.approx(1.0)
    assert res.blocks.sub_scores["RegimeMatchScore"].value == pytest.approx(0.4)
    assert res.recommendation in (GoldRecommendationAction.BUY, GoldRecommendationAction.STRONG_BUY)


def test_missing_macro_and_ml_confidence_never_fabricated() -> None:
    req = GoldDecisionRequest(
        evaluation_date=date(2026, 5, 1),
        forward=GoldForwardInput(expected_change_pct=4.0),
        technical=GoldTechnicalInput(
            trend=TrendDirection.UPTREND,
            rsi_signal=RsiSignal.NEUTRAL,
            macd_signal=MacdSignal.BULLISH,
        ),
    )
    res = evaluate_gold_recommendation(req)
    assert res.overall_status == ValidityStatus.MISSING_INPUT
    assert res.blocks.forward_composite.status == ValidityStatus.VALID
    assert res.blocks.technical_composite.value == pytest.approx(0.75)
    assert res.blocks.macro_composite.status == ValidityStatus.MISSING_INPUT
    assert res.blocks.model_composite.status == ValidityStatus.MISSING_INPUT
    assert res.decision_score is None
    assert res.confidence is None
    assert res.recommendation is None
    codes = {i.code for i in res.issues}
    assert "MISSING_MACRO_REGIME_INPUTS" in codes
    assert "MISSING_MODEL_MAPE" in codes


def test_discrepancies_and_invalid_inputs() -> None:
    disc_req = _baseline_request(expected_change_pct=8.0, max_drawdown_1y=0.05)
    disc_req.forward.predicted_price_30d = 2_020.0  # +1% vs +8% reported
    disc_req.risk.gold_close_prices_1y = [100.0, 80.0, 90.0]  # 0.20 DD vs 0.05 reported
    disc_res = evaluate_gold_recommendation(disc_req)
    codes = {i.code for i in disc_res.issues}
    assert "EXPECTED_CHANGE_DISCREPANCY" in codes
    assert "GOLD_DRAWDOWN_DISCREPANCY" in codes
    assert disc_res.overall_status == ValidityStatus.OUTLIER_REVIEW

    mismatch_req = _baseline_request()
    mismatch_req.risk.tail_corr_gold_equity = None
    mismatch_req.risk.equity_daily_returns_3y = [0.01] * 5  # mismatched vs 252 gold returns
    mismatch_res = evaluate_gold_recommendation(mismatch_req)
    assert mismatch_res.blocks.risk_composite.status == ValidityStatus.INVALID_INPUT
    assert mismatch_res.decision_score is None

    with pytest.raises(ValidationError):
        GoldWeightConfig(w_fwd=0.5, w_risk=0.5, w_tech=0.1, w_macro=0.0, w_model=0.0)
    with pytest.raises(ValidationError):
        GoldRiskInput(gold_daily_returns_3y=[-1.05])
    with pytest.raises(ValidationError):
        GoldForwardInput(current_price=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        GoldModelQualityInput(current_macro_regime_key="   ")


@pytest.mark.parametrize(
    ("expected_pct", "expected_forward"),
    [
        (-20.0, 0.0),
        (-10.0, 0.0),
        (-5.0, 0.25),
        (0.0, 0.5),
        (5.0, 0.75),
        (10.0, 1.0),
        (25.0, 1.0),
    ],
)
def test_forward_composite_clamping_and_monotonicity(
    expected_pct: float,
    expected_forward: float,
) -> None:
    req = _baseline_request(expected_change_pct=expected_pct)
    res = evaluate_gold_recommendation(req)
    assert res.blocks.forward_composite.value == pytest.approx(expected_forward)


def test_cross_block_mismatch_and_insufficient_price_drawdown_guards() -> None:
    # Single close price cannot produce valid 1Y drawdown
    one_price = _baseline_request()
    one_price.risk.max_drawdown_1y = None
    one_price.risk.gold_close_prices_1y = [2000.0]
    one_res = evaluate_gold_recommendation(one_price)
    assert one_res.blocks.sub_scores["DDScore"].status == ValidityStatus.NOT_INTERPRETABLE
    assert one_res.decision_score is None
    assert any(i.code == "INSUFFICIENT_PRICES_FOR_DRAWDOWN" for i in one_res.issues)

    # Cross-block price/volatility mismatch and unseen macro regime
    req = _baseline_request()
    req.risk.volatility_score = 0.20
    req.model_quality.volatility_score = 0.80
    req.model_quality.current_price = 1_500.0  # forward has 2_000.0
    req.model_quality.regime_match_score = None
    req.model_quality.training_regime_counts = {"NEGATIVE|RISK_OFF": 50, "LOW|TRANSITION": 50}
    req.model_quality.current_macro_regime_key = "HIGH|RISK_ON"  # unseen -> 0.0
    res = evaluate_gold_recommendation(req)
    codes = {i.code for i in res.issues}
    assert "VOLATILITY_SCORE_MISMATCH" in codes
    assert "CURRENT_PRICE_MISMATCH" in codes
    assert res.blocks.sub_scores["RegimeMatchScore"].value == pytest.approx(0.0)
    assert res.overall_status == ValidityStatus.OUTLIER_REVIEW

    # Hand-worked TailCorr discrepancy check
    eq_rets = [0.005] * 24 + [-0.05, -0.06, -0.07, -0.08, -0.09, -0.10]
    gold_rets = [0.001] * 24 + [0.02, 0.03, 0.04, 0.05, 0.06, 0.07]  # corr = -1.0
    tc_req = _baseline_request(tail_corr=0.6)
    tc_req.risk.gold_daily_returns_3y = gold_rets
    tc_req.risk.equity_daily_returns_3y = eq_rets
    tc_res = evaluate_gold_recommendation(tc_req)
    assert any(i.code == "TAIL_CORR_DISCREPANCY" for i in tc_res.issues)
