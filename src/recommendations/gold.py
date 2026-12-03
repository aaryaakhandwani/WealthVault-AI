"""Gold Quantitative Decision Engine v1.0 (`DecisionScoreGold`).

Implements Blocks 1-5 and final score aggregation directly from
`finance/gold_v1 (1).docx`, reusing `src.risk` for drawdown and tail-risk
primitives while strictly rejecting fabricated macro or ML confidence inputs.
"""

from __future__ import annotations

import math
from typing import Optional

from src.financial.enums import ValidityStatus
from src.recommendations.enums import (
    GoldRecommendationAction,
    MacroRiskRegime,
    MacdSignal,
    RealRateRegime,
    RsiSignal,
    TrendDirection,
)
from src.recommendations.schemas import (
    GoldBlockBreakdown,
    GoldDecisionRequest,
    GoldDecisionResponse,
    RecommendationIssue,
    SubScoreOutput,
)
from src.risk import (
    RiskValidationError,
    compute_historical_var_cvar,
    compute_max_drawdown,
)

_FORWARD_RET_MIN = -10.0
_FORWARD_RET_MAX = 10.0
_DD_BEST = -0.05
_DD_WORST = -0.30
_CRASH_BEST = 0.0
_CRASH_WORST = -0.10
_TC_BEST = -0.5
_TC_WORST = 0.8

_W_VOL = 0.30
_W_DD = 0.25
_W_CRASH = 0.25
_W_TAILCORR = 0.20

_W_ACC = 0.35
_W_STAB = 0.20
_W_ERR = 0.20
_W_COV = 0.15
_W_REGIME = 0.10

_REAL_RATE_SCORES: dict[RealRateRegime, float] = {
    RealRateRegime.NEGATIVE: 1.0,
    RealRateRegime.LOW: 0.8,
    RealRateRegime.NEUTRAL: 0.5,
    RealRateRegime.HIGH: 0.0,
}

_RISK_REGIME_SCORES: dict[MacroRiskRegime, float] = {
    MacroRiskRegime.RISK_OFF: 1.0,
    MacroRiskRegime.TRANSITION: 0.7,
    MacroRiskRegime.RISK_ON: 0.4,
}


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _clamp(value: float, low: float, high: float) -> float:
    return _clean_zero(min(high, max(low, value)))


def _pearson_corr(xs: list[float], ys: list[float]) -> Optional[float]:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    var_x = sum((x - mean_x) ** 2 for x in xs)
    var_y = sum((y - mean_y) ** 2 for y in ys)
    if var_x == 0.0 or var_y == 0.0:
        return None
    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return _clean_zero(cov / math.sqrt(var_x * var_y))


def _worst_status(statuses: list[ValidityStatus]) -> ValidityStatus:
    for target in (
        ValidityStatus.INVALID_INPUT,
        ValidityStatus.NOT_INTERPRETABLE,
        ValidityStatus.MISSING_INPUT,
        ValidityStatus.OUTLIER_REVIEW,
        ValidityStatus.LOW_CONFIDENCE,
    ):
        if target in statuses:
            return target
    return ValidityStatus.VALID


def _evaluate_forward_block(
    req: GoldDecisionRequest,
    issues: list[RecommendationIssue],
) -> tuple[SubScoreOutput, Optional[float]]:
    fwd = req.forward
    expected_pct: Optional[float] = fwd.expected_change_pct
    computed_pct: Optional[float] = None
    if fwd.current_price is not None and fwd.predicted_price_30d is not None:
        computed_pct = ((fwd.predicted_price_30d - fwd.current_price) / fwd.current_price) * 100.0

    status = ValidityStatus.VALID
    note: Optional[str] = None
    if expected_pct is not None and computed_pct is not None:
        if abs(expected_pct - computed_pct) > 0.5:
            status = ValidityStatus.OUTLIER_REVIEW
            note = "Provided expected_change_pct disagrees with predicted_price_30d / current_price."
            issues.append(
                RecommendationIssue(
                    code="EXPECTED_CHANGE_DISCREPANCY",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message=(
                        f"expected_change_pct ({expected_pct:.2f}%) differs from "
                        f"30D forecast change ({computed_pct:.2f}%)."
                    ),
                    field_names=[
                        "forward.expected_change_pct",
                        "forward.current_price",
                        "forward.predicted_price_30d",
                    ],
                )
            )
    elif expected_pct is None and computed_pct is not None:
        expected_pct = computed_pct
    elif expected_pct is None:
        issues.append(
            RecommendationIssue(
                code="MISSING_FORWARD_FORECAST",
                status=ValidityStatus.MISSING_INPUT,
                message="ForwardComposite_gold requires expected_change_pct or (current_price + predicted_price_30d).",
                field_names=["forward.expected_change_pct"],
            )
        )
        return (
            SubScoreOutput(
                name="ForwardComposite_gold",
                value=None,
                status=ValidityStatus.MISSING_INPUT,
            ),
            None,
        )

    clamped = _clamp(expected_pct, _FORWARD_RET_MIN, _FORWARD_RET_MAX)
    score = _clamp(0.5 + 0.5 * (clamped / 10.0), 0.0, 1.0)
    return (
        SubScoreOutput(
            name="ForwardComposite_gold",
            value=score,
            status=status,
            note=note,
        ),
        expected_pct,
    )


def _evaluate_risk_block(
    req: GoldDecisionRequest,
    sub_scores: dict[str, SubScoreOutput],
    issues: list[RecommendationIssue],
) -> tuple[SubScoreOutput, Optional[SubScoreOutput]]:
    risk = req.risk

    # 4.1 GoodVolScore = 1 - volatility_score
    if risk.volatility_score is None:
        good_vol = SubScoreOutput(
            name="GoodVolScore",
            value=None,
            status=ValidityStatus.MISSING_INPUT,
        )
        issues.append(
            RecommendationIssue(
                code="MISSING_VOLATILITY_SCORE",
                status=ValidityStatus.MISSING_INPUT,
                message="RiskComposite_gold requires risk.volatility_score in [0, 1].",
                field_names=["risk.volatility_score"],
            )
        )
    else:
        good_vol = SubScoreOutput(
            name="GoodVolScore",
            value=_clean_zero(1.0 - risk.volatility_score),
            status=ValidityStatus.VALID,
        )
    sub_scores["GoodVolScore"] = good_vol

    # 4.2 DDScore using last 252 closing prices via src.risk.compute_max_drawdown
    dd_signed: Optional[float] = None
    dd_status = ValidityStatus.VALID
    dd_note: Optional[str] = None
    if risk.gold_close_prices_1y is not None:
        if len(risk.gold_close_prices_1y) < 2:
            dd_status = ValidityStatus.NOT_INTERPRETABLE
            dd_note = "At least 2 closing prices are required to compute 1Y max drawdown."
            issues.append(
                RecommendationIssue(
                    code="INSUFFICIENT_PRICES_FOR_DRAWDOWN",
                    status=ValidityStatus.NOT_INTERPRETABLE,
                    message="gold_close_prices_1y requires at least 2 price observations.",
                    field_names=["risk.gold_close_prices_1y"],
                )
            )
        else:
            window = risk.gold_close_prices_1y[-252:]
            try:
                dd_mag = compute_max_drawdown(window)
                dd_signed = -dd_mag
                if risk.max_drawdown_1y is not None and abs(dd_mag - risk.max_drawdown_1y) > 0.01:
                    dd_status = ValidityStatus.OUTLIER_REVIEW
                    dd_note = "Provided max_drawdown_1y disagrees with computed drawdown from gold_close_prices_1y."
                    issues.append(
                        RecommendationIssue(
                            code="GOLD_DRAWDOWN_DISCREPANCY",
                            status=ValidityStatus.OUTLIER_REVIEW,
                            message=(
                                f"max_drawdown_1y ({risk.max_drawdown_1y:.4f}) disagrees with "
                                f"computed price drawdown ({dd_mag:.4f})."
                            ),
                            field_names=["risk.max_drawdown_1y", "risk.gold_close_prices_1y"],
                        )
                    )
                elif len(window) < 252:
                    dd_status = ValidityStatus.LOW_CONFIDENCE
                    dd_note = f"Computed 1Y MaxDD over {len(window)} trading days (< 252)."
            except RiskValidationError as exc:
                dd_status = ValidityStatus.INVALID_INPUT
                dd_note = str(exc)
    elif risk.max_drawdown_1y is not None:
        dd_signed = -risk.max_drawdown_1y
    else:
        dd_status = ValidityStatus.MISSING_INPUT
        issues.append(
            RecommendationIssue(
                code="MISSING_GOLD_DRAWDOWN_1Y",
                status=ValidityStatus.MISSING_INPUT,
                message="DDScore requires gold_close_prices_1y or max_drawdown_1y.",
                field_names=["risk.gold_close_prices_1y", "risk.max_drawdown_1y"],
            )
        )

    if dd_signed is not None:
        dd_clamped = min(max(dd_signed, _DD_WORST), _DD_BEST)
        dd_val = _clamp((dd_clamped - _DD_WORST) / (_DD_BEST - _DD_WORST), 0.0, 1.0)
        dd_score = SubScoreOutput(name="DDScore", value=dd_val, status=dd_status, note=dd_note)
    else:
        dd_score = SubScoreOutput(name="DDScore", value=None, status=dd_status, note=dd_note)
    sub_scores["DDScore"] = dd_score

    # 4.3 CrashScore_gold via src.risk.compute_historical_var_cvar (q=0.95 -> worst 5%)
    if risk.gold_daily_returns_3y is None or not risk.gold_daily_returns_3y:
        crash_score = SubScoreOutput(
            name="CrashScore_gold",
            value=None,
            status=ValidityStatus.MISSING_INPUT,
        )
        issues.append(
            RecommendationIssue(
                code="MISSING_GOLD_RETURNS_3Y",
                status=ValidityStatus.MISSING_INPUT,
                message="CrashScore_gold requires gold_daily_returns_3y.",
                field_names=["risk.gold_daily_returns_3y"],
            )
        )
    elif len(risk.gold_daily_returns_3y) < 20:
        crash_score = SubScoreOutput(
            name="CrashScore_gold",
            value=None,
            status=ValidityStatus.NOT_INTERPRETABLE,
            note="At least 20 daily returns needed to estimate worst 5% tail crash average.",
        )
        issues.append(
            RecommendationIssue(
                code="INSUFFICIENT_RETURNS_FOR_CRASH_SCORE",
                status=ValidityStatus.NOT_INTERPRETABLE,
                message="gold_daily_returns_3y requires >= 20 observations for 5% tail CVaR.",
                field_names=["risk.gold_daily_returns_3y"],
            )
        )
    else:
        window_ret = risk.gold_daily_returns_3y[-756:]
        var_res = compute_historical_var_cvar(window_ret, confidence_level=0.95)
        crash_clamped = min(max(var_res.cvar_return, _CRASH_WORST), _CRASH_BEST)
        crash_val = _clamp((crash_clamped - _CRASH_WORST) / (_CRASH_BEST - _CRASH_WORST), 0.0, 1.0)
        crash_status = ValidityStatus.LOW_CONFIDENCE if len(window_ret) < 252 else ValidityStatus.VALID
        crash_note = (
            f"Computed tail CVaR across {len(window_ret)} observations (< 252)."
            if len(window_ret) < 252
            else None
        )
        crash_score = SubScoreOutput(
            name="CrashScore_gold",
            value=crash_val,
            status=crash_status,
            note=crash_note,
        )
    sub_scores["CrashScore_gold"] = crash_score

    # 4.4 TailCorrScore_gold vs equity index worst 10% days (trailing 3Y = 756 days)
    tail_corr_score: SubScoreOutput
    computed_tail_corr: Optional[float] = None
    tail_corr_series_status: Optional[ValidityStatus] = None
    tail_corr_series_note: Optional[str] = None
    if risk.gold_daily_returns_3y is not None and risk.equity_daily_returns_3y is not None:
        g_rets = risk.gold_daily_returns_3y[-756:]
        e_rets = risk.equity_daily_returns_3y[-756:]
        if len(risk.gold_daily_returns_3y) != len(risk.equity_daily_returns_3y):
            tail_corr_series_status = ValidityStatus.INVALID_INPUT
            tail_corr_series_note = "gold_daily_returns_3y and equity_daily_returns_3y must be equal length."
            issues.append(
                RecommendationIssue(
                    code="RETURN_SERIES_LENGTH_MISMATCH",
                    status=ValidityStatus.INVALID_INPUT,
                    message=(
                        f"gold_daily_returns_3y ({len(risk.gold_daily_returns_3y)}) and "
                        f"equity_daily_returns_3y ({len(risk.equity_daily_returns_3y)}) must have equal length."
                    ),
                    field_names=["risk.gold_daily_returns_3y", "risk.equity_daily_returns_3y"],
                )
            )
        elif len(e_rets) < 20:
            tail_corr_series_status = ValidityStatus.NOT_INTERPRETABLE
            tail_corr_series_note = "At least 20 paired returns needed for 10% equity tail correlation."
        else:
            q10 = compute_historical_var_cvar(e_rets, confidence_level=0.90).var_return
            tail_pairs = [(g, e) for g, e in zip(g_rets, e_rets) if e <= q10]
            computed_tail_corr = _pearson_corr([p[0] for p in tail_pairs], [p[1] for p in tail_pairs])
            if computed_tail_corr is None:
                tail_corr_series_status = ValidityStatus.NOT_INTERPRETABLE
                tail_corr_series_note = "Equity tail subset lacks variance or sufficient points for correlation."
            elif len(e_rets) < 252:
                tail_corr_series_status = ValidityStatus.LOW_CONFIDENCE
                tail_corr_series_note = f"Computed equity tail correlation over {len(e_rets)} paired days (< 252)."
            else:
                tail_corr_series_status = ValidityStatus.VALID

    if risk.tail_corr_gold_equity is not None:
        tc_val_raw = risk.tail_corr_gold_equity
        tc_status = ValidityStatus.VALID
        tc_note = None
        if tail_corr_series_status == ValidityStatus.INVALID_INPUT:
            tc_status = ValidityStatus.INVALID_INPUT
            tc_note = tail_corr_series_note
        elif computed_tail_corr is not None and abs(tc_val_raw - computed_tail_corr) > 0.05:
            tc_status = ValidityStatus.OUTLIER_REVIEW
            tc_note = "Provided tail_corr_gold_equity disagrees with computed equity tail correlation."
            issues.append(
                RecommendationIssue(
                    code="TAIL_CORR_DISCREPANCY",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message=(
                        f"tail_corr_gold_equity ({tc_val_raw:.4f}) disagrees with computed "
                        f"equity tail correlation ({computed_tail_corr:.4f})."
                    ),
                    field_names=["risk.tail_corr_gold_equity", "risk.equity_daily_returns_3y"],
                )
            )
        tc_clamped = min(max(tc_val_raw, _TC_BEST), _TC_WORST)
        tc_val = _clamp((_TC_WORST - tc_clamped) / (_TC_WORST - _TC_BEST), 0.0, 1.0)
        tail_corr_score = (
            SubScoreOutput(name="TailCorrScore_gold", value=None, status=ValidityStatus.INVALID_INPUT, note=tc_note)
            if tc_status == ValidityStatus.INVALID_INPUT
            else SubScoreOutput(name="TailCorrScore_gold", value=tc_val, status=tc_status, note=tc_note)
        )
    elif computed_tail_corr is not None and tail_corr_series_status is not None:
        tc_clamped = min(max(computed_tail_corr, _TC_BEST), _TC_WORST)
        tc_val = _clamp((_TC_WORST - tc_clamped) / (_TC_WORST - _TC_BEST), 0.0, 1.0)
        tail_corr_score = SubScoreOutput(
            name="TailCorrScore_gold",
            value=tc_val,
            status=tail_corr_series_status,
            note=tail_corr_series_note,
        )
    elif tail_corr_series_status is not None:
        tail_corr_score = SubScoreOutput(
            name="TailCorrScore_gold",
            value=None,
            status=tail_corr_series_status,
            note=tail_corr_series_note,
        )
    else:
        tail_corr_score = SubScoreOutput(
            name="TailCorrScore_gold",
            value=None,
            status=ValidityStatus.MISSING_INPUT,
        )
        issues.append(
            RecommendationIssue(
                code="MISSING_EQUITY_TAIL_CORRELATION",
                status=ValidityStatus.MISSING_INPUT,
                message="TailCorrScore_gold requires tail_corr_gold_equity or aligned gold & equity daily returns.",
                field_names=["risk.tail_corr_gold_equity", "risk.equity_daily_returns_3y"],
            )
        )
    sub_scores["TailCorrScore_gold"] = tail_corr_score

    parts = [good_vol, dd_score, crash_score, tail_corr_score]
    if any(p.value is None for p in parts):
        return (
            SubScoreOutput(
                name="RiskComposite_gold",
                value=None,
                status=_worst_status([p.status for p in parts]),
            ),
            tail_corr_score,
        )

    assert good_vol.value is not None and dd_score.value is not None
    assert crash_score.value is not None and tail_corr_score.value is not None
    risk_composite = (
        _W_VOL * good_vol.value
        + _W_DD * dd_score.value
        + _W_CRASH * crash_score.value
        + _W_TAILCORR * tail_corr_score.value
    )
    return (
        SubScoreOutput(
            name="RiskComposite_gold",
            value=_clamp(risk_composite, 0.0, 1.0),
            status=_worst_status([p.status for p in parts]),
        ),
        tail_corr_score,
    )


def _evaluate_technical_block(
    req: GoldDecisionRequest,
    sub_scores: dict[str, SubScoreOutput],
    issues: list[RecommendationIssue],
) -> SubScoreOutput:
    tech = req.technical
    if tech.trend is None or tech.rsi_signal is None or tech.macd_signal is None:
        issues.append(
            RecommendationIssue(
                code="MISSING_TECHNICAL_SIGNALS",
                status=ValidityStatus.MISSING_INPUT,
                message="TechnicalComposite_gold requires trend, rsi_signal, and macd_signal.",
                field_names=["technical.trend", "technical.rsi_signal", "technical.macd_signal"],
            )
        )
        return SubScoreOutput(
            name="TechnicalComposite_gold",
            value=None,
            status=ValidityStatus.MISSING_INPUT,
        )

    if tech.trend == TrendDirection.STABLE:
        rsi_agree = 0.5
        macd_agree = 0.5
    elif tech.trend == TrendDirection.UPTREND:
        rsi_agree = {
            RsiSignal.OVERSOLD: 1.0,
            RsiSignal.NEUTRAL: 0.5,
            RsiSignal.OVERBOUGHT: 0.0,
        }[tech.rsi_signal]
        macd_agree = 1.0 if tech.macd_signal == MacdSignal.BULLISH else 0.0
    else:  # TrendDirection.DOWNTREND
        rsi_agree = {
            RsiSignal.OVERBOUGHT: 1.0,
            RsiSignal.NEUTRAL: 0.5,
            RsiSignal.OVERSOLD: 0.0,
        }[tech.rsi_signal]
        macd_agree = 1.0 if tech.macd_signal == MacdSignal.BEARISH else 0.0

    sub_scores["RSI_Agree"] = SubScoreOutput(name="RSI_Agree", value=rsi_agree, status=ValidityStatus.VALID)
    sub_scores["MACD_Agree"] = SubScoreOutput(name="MACD_Agree", value=macd_agree, status=ValidityStatus.VALID)

    return SubScoreOutput(
        name="TechnicalComposite_gold",
        value=_clean_zero(0.5 * rsi_agree + 0.5 * macd_agree),
        status=ValidityStatus.VALID,
    )


def _evaluate_macro_block(
    req: GoldDecisionRequest,
    *,
    forward_block: SubScoreOutput,
    tail_corr_score: SubScoreOutput,
    sub_scores: dict[str, SubScoreOutput],
    issues: list[RecommendationIssue],
) -> tuple[SubScoreOutput, SubScoreOutput]:
    macro = req.macro
    if macro.real_rate_regime is None or macro.risk_regime is None:
        issues.append(
            RecommendationIssue(
                code="MISSING_MACRO_REGIME_INPUTS",
                status=ValidityStatus.MISSING_INPUT,
                message="MacroComposite_gold requires real_rate_regime and risk_regime (never fabricated).",
                field_names=["macro.real_rate_regime", "macro.risk_regime"],
            )
        )
        hedge = SubScoreOutput(name="HedgeScore_gold", value=None, status=ValidityStatus.MISSING_INPUT)
        sub_scores["HedgeScore_gold"] = hedge
        return (
            SubScoreOutput(name="MacroComposite_gold", value=None, status=ValidityStatus.MISSING_INPUT),
            hedge,
        )

    rr_score = _REAL_RATE_SCORES[macro.real_rate_regime]
    risk_reg_score = _RISK_REGIME_SCORES[macro.risk_regime]
    sub_scores["RRScore"] = SubScoreOutput(name="RRScore", value=rr_score, status=ValidityStatus.VALID)
    sub_scores["RiskRegScore"] = SubScoreOutput(
        name="RiskRegScore", value=risk_reg_score, status=ValidityStatus.VALID
    )

    if tail_corr_score.value is None:
        hedge = SubScoreOutput(
            name="HedgeScore_gold",
            value=None,
            status=tail_corr_score.status,
            note="Requires TailCorrScore_gold for diversification hedge component.",
        )
        return (
            SubScoreOutput(
                name="MacroComposite_gold",
                value=None,
                status=tail_corr_score.status,
            ),
            hedge,
        )

    hedge_val = (rr_score + risk_reg_score + tail_corr_score.value) / 3.0
    hedge = SubScoreOutput(
        name="HedgeScore_gold",
        value=_clamp(hedge_val, 0.0, 1.0),
        status=tail_corr_score.status,
    )

    if forward_block.value is None:
        return (
            SubScoreOutput(
                name="MacroComposite_gold",
                value=None,
                status=forward_block.status,
                note="Requires ForwardComposite_gold for 40% forward weighting (§6.4).",
            ),
            hedge,
        )

    macro_val = 0.6 * hedge_val + 0.4 * forward_block.value
    return (
        SubScoreOutput(
            name="MacroComposite_gold",
            value=_clamp(macro_val, 0.0, 1.0),
            status=_worst_status([hedge.status, forward_block.status]),
        ),
        hedge,
    )


def _evaluate_model_block(
    req: GoldDecisionRequest,
    sub_scores: dict[str, SubScoreOutput],
    issues: list[RecommendationIssue],
) -> SubScoreOutput:
    mq = req.model_quality

    # 7.1 AccScore
    if mq.mape is None:
        acc = SubScoreOutput(name="AccScore", value=None, status=ValidityStatus.MISSING_INPUT)
        issues.append(
            RecommendationIssue(
                code="MISSING_MODEL_MAPE",
                status=ValidityStatus.MISSING_INPUT,
                message="ModelComposite_gold requires model_quality.mape.",
                field_names=["model_quality.mape"],
            )
        )
    else:
        acc = SubScoreOutput(
            name="AccScore",
            value=_clamp(1.0 - mq.mape / 100.0, 0.0, 1.0),
            status=ValidityStatus.VALID,
        )
    sub_scores["AccScore"] = acc

    # 7.2 StabScore
    vol_score = mq.volatility_score if mq.volatility_score is not None else req.risk.volatility_score
    stab_status = ValidityStatus.VALID
    stab_note: Optional[str] = None
    if (
        mq.volatility_score is not None
        and req.risk.volatility_score is not None
        and abs(mq.volatility_score - req.risk.volatility_score) > 0.01
    ):
        stab_status = ValidityStatus.OUTLIER_REVIEW
        stab_note = "model_quality.volatility_score disagrees with risk.volatility_score."
        issues.append(
            RecommendationIssue(
                code="VOLATILITY_SCORE_MISMATCH",
                status=ValidityStatus.OUTLIER_REVIEW,
                message=(
                    f"model_quality.volatility_score ({mq.volatility_score:.4f}) disagrees with "
                    f"risk.volatility_score ({req.risk.volatility_score:.4f})."
                ),
                field_names=["model_quality.volatility_score", "risk.volatility_score"],
            )
        )
    if vol_score is None:
        stab = SubScoreOutput(name="StabScore", value=None, status=ValidityStatus.MISSING_INPUT)
    else:
        stab = SubScoreOutput(
            name="StabScore",
            value=_clean_zero(1.0 - vol_score),
            status=stab_status,
            note=stab_note,
        )
    sub_scores["StabScore"] = stab

    # 7.3 ErrStabScore
    cur_price = mq.current_price if mq.current_price is not None else req.forward.current_price
    err_status = ValidityStatus.VALID
    err_note: Optional[str] = None
    if (
        mq.current_price is not None
        and req.forward.current_price is not None
        and abs(mq.current_price - req.forward.current_price) / max(req.forward.current_price, 1.0) > 0.005
    ):
        err_status = ValidityStatus.OUTLIER_REVIEW
        err_note = "model_quality.current_price disagrees with forward.current_price."
        issues.append(
            RecommendationIssue(
                code="CURRENT_PRICE_MISMATCH",
                status=ValidityStatus.OUTLIER_REVIEW,
                message=(
                    f"model_quality.current_price ({mq.current_price:.4f}) disagrees with "
                    f"forward.current_price ({req.forward.current_price:.4f})."
                ),
                field_names=["model_quality.current_price", "forward.current_price"],
            )
        )
    if mq.error_series is None or len(mq.error_series) < 2 or cur_price is None:
        err_stab = SubScoreOutput(
            name="ErrStabScore",
            value=None,
            status=ValidityStatus.MISSING_INPUT,
            note="Requires error_series (>=2 errors) and positive current_price.",
        )
        issues.append(
            RecommendationIssue(
                code="MISSING_ERROR_STABILITY_INPUTS",
                status=ValidityStatus.MISSING_INPUT,
                message="ErrStabScore requires error_series (>=2 observations) and current_price.",
                field_names=["model_quality.error_series", "model_quality.current_price"],
            )
        )
    else:
        errs = mq.error_series
        mean_err = sum(errs) / len(errs)
        std_err = math.sqrt(sum((e - mean_err) ** 2 for e in errs) / (len(errs) - 1))
        mean_max = 0.02 * cur_price
        std_max = 0.03 * cur_price
        mean_bias_score = _clamp(1.0 - abs(mean_err) / mean_max, 0.0, 1.0)
        std_score = _clamp(1.0 - std_err / std_max, 0.0, 1.0)
        err_stab = SubScoreOutput(
            name="ErrStabScore",
            value=_clean_zero(0.5 * mean_bias_score + 0.5 * std_score),
            status=err_status,
            note=err_note,
        )
    sub_scores["ErrStabScore"] = err_stab

    # 7.4 CoverageScore
    if mq.coverage_years is None:
        cov = SubScoreOutput(name="CoverageScore", value=None, status=ValidityStatus.MISSING_INPUT)
        issues.append(
            RecommendationIssue(
                code="MISSING_COVERAGE_YEARS",
                status=ValidityStatus.MISSING_INPUT,
                message="CoverageScore requires model_quality.coverage_years.",
                field_names=["model_quality.coverage_years"],
            )
        )
    else:
        cy = mq.coverage_years
        cov_val = 0.0 if cy <= 3.0 else (1.0 if cy >= 10.0 else (cy - 3.0) / 7.0)
        cov = SubScoreOutput(name="CoverageScore", value=_clean_zero(cov_val), status=ValidityStatus.VALID)
    sub_scores["CoverageScore"] = cov

    # 7.5 RegimeMatchScore
    if mq.regime_match_score is not None:
        regime_match = SubScoreOutput(
            name="RegimeMatchScore",
            value=mq.regime_match_score,
            status=ValidityStatus.VALID,
        )
    elif mq.training_regime_counts is not None and mq.current_macro_regime_key is not None:
        total_cnt = sum(mq.training_regime_counts.values())
        if total_cnt <= 0:
            regime_match = SubScoreOutput(
                name="RegimeMatchScore",
                value=None,
                status=ValidityStatus.INVALID_INPUT,
                note="training_regime_counts must sum to > 0.",
            )
        else:
            freqs = {k: cnt / total_cnt for k, cnt in mq.training_regime_counts.items()}
            non_zero = [p for p in freqs.values() if p > 0.0]
            p_raw = freqs.get(mq.current_macro_regime_key, 0.0)
            p_min = min(non_zero)
            p_max = max(non_zero)
            if p_raw == 0.0:
                score_rm = 0.0
            elif p_max == p_min:
                score_rm = 1.0
            else:
                score_rm = _clamp((p_raw - p_min) / (p_max - p_min), 0.0, 1.0)
            regime_match = SubScoreOutput(
                name="RegimeMatchScore",
                value=score_rm,
                status=ValidityStatus.VALID,
            )
    else:
        regime_match = SubScoreOutput(
            name="RegimeMatchScore",
            value=None,
            status=ValidityStatus.MISSING_INPUT,
        )
        issues.append(
            RecommendationIssue(
                code="MISSING_REGIME_MATCH",
                status=ValidityStatus.MISSING_INPUT,
                message="RegimeMatchScore requires regime_match_score or (training_regime_counts + current_macro_regime_key).",
                field_names=["model_quality.regime_match_score", "model_quality.training_regime_counts"],
            )
        )
    sub_scores["RegimeMatchScore"] = regime_match

    parts = [acc, stab, err_stab, cov, regime_match]
    if any(p.value is None for p in parts):
        return SubScoreOutput(
            name="ModelComposite_gold",
            value=None,
            status=_worst_status([p.status for p in parts]),
        )

    assert acc.value is not None and stab.value is not None and err_stab.value is not None
    assert cov.value is not None and regime_match.value is not None
    mc = (
        _W_ACC * acc.value
        + _W_STAB * stab.value
        + _W_ERR * err_stab.value
        + _W_COV * cov.value
        + _W_REGIME * regime_match.value
    )
    return SubScoreOutput(
        name="ModelComposite_gold",
        value=_clamp(mc, 0.0, 1.0),
        status=_worst_status([p.status for p in parts]),
    )


def _map_action(decision_score: float) -> GoldRecommendationAction:
    if decision_score < 0.20:
        return GoldRecommendationAction.STRONG_SELL
    if decision_score < 0.35:
        return GoldRecommendationAction.SELL
    if decision_score <= 0.65:
        return GoldRecommendationAction.HOLD
    if decision_score <= 0.80:
        return GoldRecommendationAction.BUY
    return GoldRecommendationAction.STRONG_BUY


def evaluate_gold_recommendation(request: GoldDecisionRequest) -> GoldDecisionResponse:
    """Evaluate `DecisionScoreGold`, confidence, and discrete recommendation without fabrication."""
    issues: list[RecommendationIssue] = []
    sub_scores: dict[str, SubScoreOutput] = {}

    forward_block, _ = _evaluate_forward_block(request, issues)
    risk_block, tail_corr_score = _evaluate_risk_block(request, sub_scores, issues)
    assert tail_corr_score is not None
    technical_block = _evaluate_technical_block(request, sub_scores, issues)
    macro_block, hedge_block = _evaluate_macro_block(
        request,
        forward_block=forward_block,
        tail_corr_score=tail_corr_score,
        sub_scores=sub_scores,
        issues=issues,
    )
    model_block = _evaluate_model_block(request, sub_scores, issues)

    blocks = GoldBlockBreakdown(
        forward_composite=forward_block,
        risk_composite=risk_block,
        technical_composite=technical_block,
        macro_composite=macro_block,
        hedge_score=hedge_block,
        model_composite=model_block,
        sub_scores=sub_scores,
    )

    required_blocks = [forward_block, risk_block, technical_block, macro_block, model_block]
    if any(b.value is None for b in required_blocks):
        return GoldDecisionResponse(
            asset_symbol=request.asset_symbol,
            evaluation_date=request.evaluation_date,
            overall_status=_worst_status([b.status for b in required_blocks]),
            blocks=blocks,
            issues=issues,
        )

    assert forward_block.value is not None and risk_block.value is not None
    assert technical_block.value is not None and macro_block.value is not None
    assert model_block.value is not None

    w = request.weights
    pre_score = _clamp(
        w.w_fwd * forward_block.value
        + w.w_risk * risk_block.value
        + w.w_tech * technical_block.value
        + w.w_macro * macro_block.value
        + w.w_model * model_block.value,
        0.0,
        1.0,
    )
    confidence = model_block.value
    conf_multiplier = _clean_zero(0.5 + 0.5 * confidence)
    decision_score = _clamp(pre_score * conf_multiplier, 0.0, 1.0)
    action = _map_action(decision_score)

    return GoldDecisionResponse(
        asset_symbol=request.asset_symbol,
        evaluation_date=request.evaluation_date,
        overall_status=_worst_status([b.status for b in required_blocks]),
        pre_decision_score=pre_score,
        confidence=confidence,
        confidence_multiplier=conf_multiplier,
        decision_score=decision_score,
        recommendation=action,
        blocks=blocks,
        issues=issues,
    )
