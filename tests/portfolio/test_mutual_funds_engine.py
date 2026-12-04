from datetime import date

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.financial.enums import ValidityStatus
from src.main import app
from src.portfolio import (
    FundHorizonBucket,
    FundPrimitiveMetrics,
    FundRecommendationAction,
    FundRole,
    MutualFundConfig,
    MutualFundEvaluationRequest,
    MutualFundInput,
    evaluate_mutual_funds,
)

client = TestClient(app)


def _rich_fund(
    fund_id: str,
    *,
    category: str = "Large Cap",
    sharpe: float = 1.5,
    sortino: float = 2.0,
    max_dd: float = -0.10,
    hit: float = 0.70,
    alpha: float = 0.04,
    alpha_vol: float = 0.01,
    alpha_hit: float = 0.75,
    ir: float = 0.80,
    up_cap: float = 1.10,
    down_cap: float = 0.75,
    alpha_trend: float = 0.005,
    fwd_trend: float = 0.004,
    hit_change: float = 0.05,
    flow: float = 0.02,
    ret_1y: float = 0.18,
    ret_3y: float = 0.45,
    bench_ret_3y: float = 0.32,
    expense_ratio: float = 0.005,
    active_share: float = 0.45,
    style_var_size: float = 0.05,
    style_var_value: float = 0.05,
    sector_drift: float = 0.04,
    turnover: float = 0.30,
    nc_pos: float = 0.40,
    strat_dev: float = 0.25,
    cvar: float = -0.025,
    crash_excess: float = 0.04,
    recovery_days: float = 25.0,
    vol_cluster: float = 0.15,
    reg_excess: float = 0.03,
    reg_sharpe: float = 1.1,
    time_trend: float = 0.02,
    time_var: float = 0.01,
) -> MutualFundInput:
    return MutualFundInput(
        fund_id=fund_id,
        category=category,
        expense_ratio=expense_ratio,
        primitives=FundPrimitiveMetrics(
            sharpe_3y=sharpe,
            sortino_3y=sortino,
            max_drawdown_3y_signed=max_dd,
            hit_ratio_3y=hit,
            alpha_mean=alpha,
            alpha_vol=alpha_vol,
            alpha_hit=alpha_hit,
            ir_mean=ir,
            upside_capture=up_cap,
            downside_capture=down_cap,
            alpha_trend=alpha_trend,
            forward_alpha_trend=fwd_trend,
            hit_change=hit_change,
            avg_flow_6m=flow,
            ret_1y=ret_1y,
            ret_3y=ret_3y,
            benchmark_ret_3y=bench_ret_3y,
            active_share=active_share,
            style_var_size=style_var_size,
            style_var_value=style_var_value,
            sector_drift=sector_drift,
            turnover_avg=turnover,
            non_consensus_pos=nc_pos,
            strategy_dev=strat_dev,
            cvar_95_return=cvar,
            crash_excess=crash_excess,
            recovery_avg_days=recovery_days,
            vol_cluster=vol_cluster,
            regime_excess_ret=reg_excess,
            regime_sharpe=reg_sharpe,
            time_trend_composite=time_trend,
            time_variance_composite=time_var,
        ),
    )


def test_peer_ranking_separates_leader_and_laggard() -> None:
    leader = _rich_fund("MF_TOP", category="Large Cap")
    middle = _rich_fund(
        "MF_MID",
        category="Large Cap",
        sharpe=0.9,
        sortino=1.2,
        max_dd=-0.18,
        hit=0.50,
        alpha=0.015,
        alpha_vol=0.03,
        alpha_hit=0.55,
        ir=0.3,
        up_cap=0.95,
        down_cap=0.95,
        fwd_trend=0.0,
        hit_change=0.0,
        flow=0.0,
        ret_1y=0.12,
        ret_3y=0.35,
        cvar=-0.045,
        crash_excess=0.0,
        recovery_days=60.0,
        vol_cluster=0.40,
        reg_excess=0.0,
        reg_sharpe=0.5,
        time_trend=0.0,
        time_var=0.05,
        expense_ratio=0.012,
    )
    laggard = _rich_fund(
        "MF_LOW",
        category="Small Cap",
        sharpe=0.2,
        sortino=0.3,
        max_dd=-0.35,
        hit=0.25,
        alpha=-0.03,
        alpha_vol=0.06,
        alpha_hit=0.20,
        ir=-0.5,
        up_cap=0.80,
        down_cap=1.25,
        alpha_trend=-0.05,  # triggers skill decay penalty
        fwd_trend=-0.03,
        hit_change=-0.10,
        flow=-0.04,
        ret_1y=0.02,
        ret_3y=0.10,
        cvar=-0.08,
        crash_excess=-0.08,
        recovery_days=140.0,
        vol_cluster=0.75,
        reg_excess=-0.06,
        reg_sharpe=-0.2,
        time_trend=-0.05,
        time_var=0.12,
        expense_ratio=0.022,
        active_share=0.20,
        nc_pos=0.15,
        strat_dev=0.10,
    )

    res = evaluate_mutual_funds(
        MutualFundEvaluationRequest(
            evaluation_date=date(2026, 5, 1),
            funds=[leader, middle, laggard],
            config=MutualFundConfig(alpha_decay_trend_threshold=0.01),
        )
    )
    by_id = {r.fund_id: r for r in res.results}

    top_res = by_id["MF_TOP"]
    low_res = by_id["MF_LOW"]
    assert top_res.decision_score > by_id["MF_MID"].decision_score > low_res.decision_score
    assert top_res.data_coverage == pytest.approx(1.0)
    assert top_res.recommendation == FundRecommendationAction.STRONG_BUY
    assert top_res.investor_profile.role == FundRole.CORE
    assert top_res.investor_profile.sip_suitable is True
    assert low_res.layers.skill_decay_flag is True
    assert low_res.recommendation == FundRecommendationAction.SELL
    assert low_res.investor_profile.role == FundRole.SATELLITE
    assert low_res.investor_profile.horizon_bucket == FundHorizonBucket.VERY_LONG


def test_raw_time_series_derivation_and_churn_control() -> None:
    # 275 daily returns (>252) so rolling alpha, IR, Sharpe, Sortino, CVaR, crash windows all derive automatically
    bench_rets = [0.0005 if i % 2 == 0 else -0.0003 for i in range(275)]
    good_rets = [b + 0.0004 for b in bench_rets]
    weak_rets = [b - 0.0003 for b in bench_rets]
    # Inject a crash window at [100, 105)
    for k in range(100, 105):
        bench_rets[k] = -0.02
        good_rets[k] = -0.01
        weak_rets[k] = -0.03

    f1 = MutualFundInput(
        fund_id="TS_GOOD",
        category="Flexi Cap",
        expense_ratio=0.006,
        daily_returns=good_rets,
        benchmark_daily_returns=bench_rets,
        monthly_aum=[100.0, 102.0, 106.0],
        monthly_returns=[0.01, 0.01, 0.01],
        holding_weights={"HDFCBANK": 0.50, "INFY": 0.50},
        benchmark_holding_weights={"HDFCBANK": 0.25, "INFY": 0.25, "RELIANCE": 0.50},
        sector_weights_quarterly=[{"FIN": 0.5, "IT": 0.5}, {"FIN": 0.6, "IT": 0.4}],
        previous_decision_score=0.58,
        previous_recommendation=FundRecommendationAction.HOLD,
        previous_evaluation_date=date(2026, 4, 20),  # 11 days < 30 -> churn control eligible if <=0.10 delta
    )
    f2 = MutualFundInput(
        fund_id="TS_WEAK",
        category="Flexi Cap",
        expense_ratio=0.018,
        daily_returns=weak_rets,
        benchmark_daily_returns=bench_rets,
        monthly_aum=[100.0, 99.0, 95.0],
        monthly_returns=[0.01, 0.01, 0.01],
        holding_weights={"HDFCBANK": 0.25, "INFY": 0.25, "RELIANCE": 0.50},
        benchmark_holding_weights={"HDFCBANK": 0.25, "INFY": 0.25, "RELIANCE": 0.50},
        sector_weights_quarterly=[{"FIN": 0.3, "IT": 0.7}, {"FIN": 0.7, "IT": 0.3}],
    )

    res = evaluate_mutual_funds(
        MutualFundEvaluationRequest(
            evaluation_date=date(2026, 5, 1),
            funds=[f1, f2],
            crash_windows=[(100, 105)],
        )
    )
    r1 = res.results[0]
    assert r1.raw_primitives["sharpe_3y"] is not None
    assert r1.raw_primitives["alpha_mean"] is not None and r1.raw_primitives["alpha_mean"] > 0.0
    assert r1.raw_primitives["crash_excess"] is not None and r1.raw_primitives["crash_excess"] > 0.0
    assert r1.raw_primitives["active_share"] == pytest.approx(0.50)
    assert r1.data_coverage > 0.5


def test_sparse_fund_data_coverage_and_endpoint() -> None:
    payload = {
        "evaluation_date": "2026-05-01",
        "funds": [
            {"fund_id": "SPARSE_A", "category": "Large Cap"},
            {"fund_id": "SPARSE_B", "category": "Large Cap"},
        ],
    }
    resp = client.post("/api/v1/portfolio/mutual-funds/evaluate", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["fund_count"] == 2
    assert body["results"][0]["data_coverage"] == 0.0
    assert body["results"][0]["validity_status"] == ValidityStatus.LOW_CONFIDENCE.value

    with pytest.raises(ValidationError):
        MutualFundInput(
            fund_id="BAD",
            category="Large Cap",
            monthly_aum=[100.0, 110.0],
            monthly_returns=[0.01],  # mismatched lengths
        )
