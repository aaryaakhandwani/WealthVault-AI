"""Unit and formula-reconciliation tests for Multi-Factor Equity Scoring Engine."""

from __future__ import annotations

from datetime import date, timedelta
import pytest

from src.financial.enums import ValidityStatus
from src.financial.equity_enums import EquityRecommendationAction, PeerGroupScope
from src.financial.equity_schemas import (
    EquityChurnStateInput,
    EquityFundamentalPointInTimeInput,
    EquityMarketContextInput,
    EquityPriceSeriesInput,
    EquityQuarterlyPointInTimeInput,
    EquityScoringPolicyConfig,
    EquityScoringRequest,
    EquityStockInput,
    EquityUspInput,
    FactorEfficacyObservation,
    MacroRegimeFlags,
    MomentumHorizonWeights,
    RegimeFactorGroupWeights,
    SectorUspWeights,
)
from src.financial.equity_scoring import (
    compute_factor_predictive_weights,
    resolve_macro_decision_weights,
    score_equity_universe,
)
from src.financial.exceptions import FinancialValidationError
from src.risk.regime import EquityMarketRegime


def _make_full_stock(
    ticker: str,
    sector: str,
    *,
    roe: float,
    rev_growth: float,
    margin: float,
    rnd: float | None,
    de: float,
    rev_yoy: float,
    eps_yoy: float,
    om_q0: float,
    om_change: float,
    ret_1m: float,
    ret_3m: float,
    ret_6m: float,
    ret_12m: float = 0.20,
    vol: float = 0.20,
    above_ma50: bool = True,
    prof_years: int = 3,
) -> EquityStockInput:
    price = 120.0 if above_ma50 else 90.0
    return EquityStockInput(
        ticker=ticker,
        sector=sector,
        prices=EquityPriceSeriesInput(
            current_price=price,
            ma50=100.0,
            ret_1m=ret_1m,
            ret_3m=ret_3m,
            ret_6m=ret_6m,
            ret_12m=ret_12m,
            annualized_volatility_1y=vol,
        ),
        fundamentals=EquityFundamentalPointInTimeInput(
            roe=roe,
            rev_growth_yoy=rev_growth,
            profit_margin=margin,
            rnd_intensity=rnd,
            debt_to_equity=de,
        ),
        quarterly=EquityQuarterlyPointInTimeInput(
            rev_yoy=rev_yoy,
            eps_yoy=eps_yoy,
            margin_level_q0=om_q0,
            margin_change_yoy=om_change,
        ),
        usp=EquityUspInput(profitable_years_last_3=prof_years),
    )


def test_hand_worked_three_stock_decision_score_and_actions() -> None:
    """Verify exact intermediate scores, MA50 trend filter, USP, BaselineHealth, and DecisionScore."""
    stocks = [
        _make_full_stock(
            "ALPHA",
            "TECH",
            roe=0.30,
            rev_growth=0.25,
            margin=0.25,
            rnd=0.10,
            de=0.20,
            rev_yoy=0.25,
            eps_yoy=0.30,
            om_q0=0.25,
            om_change=0.05,
            ret_1m=0.10,
            ret_3m=0.20,
            ret_6m=0.30,
            vol=0.15,
            above_ma50=True,
            prof_years=3,
        ),
        _make_full_stock(
            "MIDCO",
            "TECH",
            roe=0.15,
            rev_growth=0.10,
            margin=0.15,
            rnd=0.05,
            de=0.50,
            rev_yoy=0.10,
            eps_yoy=0.10,
            om_q0=0.15,
            om_change=0.0,
            ret_1m=0.02,
            ret_3m=0.05,
            ret_6m=0.10,
            vol=0.25,
            above_ma50=False,  # 0.5 momentum multiplier
            prof_years=2,
        ),
        _make_full_stock(
            "LAGGARD",
            "TECH",
            roe=-0.05,
            rev_growth=-0.10,
            margin=-0.02,
            rnd=0.01,
            de=1.20,
            rev_yoy=-0.05,
            eps_yoy=-0.20,
            om_q0=-0.01,
            om_change=-0.04,
            ret_1m=-0.05,
            ret_3m=-0.10,
            ret_6m=-0.15,
            vol=0.40,
            above_ma50=False,
            prof_years=0,
        ),
    ]
    req = EquityScoringRequest(
        as_of_date=date(2026, 6, 30),
        stocks=stocks,
        macro_flags=MacroRegimeFlags(macro_hv=0, macro_ro=0),
        policy=EquityScoringPolicyConfig(sector_de_thresholds={"TECH": 0.5}),
    )
    resp = score_equity_universe(req)
    assert len(resp.results) == 3
    by_t = {r.ticker: r for r in resp.results}

    # ALPHA ranks #1 across all metrics -> percentile = 1.0, USP2=1.0, USP3=1.0 (0.20 <= 0.35)
    alpha = by_t["ALPHA"]
    assert alpha.peer_scope_used == PeerGroupScope.UNIVERSE  # 3 < 20
    assert alpha.factor_breakdown.fundamental_score == pytest.approx(1.0)
    assert alpha.factor_breakdown.quarterly_score == pytest.approx(1.0)
    assert alpha.factor_breakdown.momentum_score == pytest.approx(1.0)
    assert alpha.factor_breakdown.risk_score == pytest.approx(1.0)
    assert alpha.factor_breakdown.usp_score == pytest.approx(1.0)
    assert alpha.factor_breakdown.baseline_health == pytest.approx(1.0)
    assert alpha.decision_score == pytest.approx(1.0)
    assert alpha.recommendation == EquityRecommendationAction.BUY
    assert alpha.validity_status == ValidityStatus.VALID

    # MIDCO ranks middle -> atomic scores 0.5; below MA50 -> momentum = 0.25; USP2=0.5, USP3=0.5 -> USP=0.5
    # Fund=0.5, Qtr=0.5, BQ = 0.8*0.5 + 0.2*0.5 = 0.5, BaselineHealth=1.0
    # FundComp = 0.6*0.5 + 0.4*0.5 = 0.5; Decision = 0.45*0.5 + 0.45*0.25 + 0.10*0.5 = 0.3875
    mid = by_t["MIDCO"]
    assert mid.factor_breakdown.momentum_score == pytest.approx(0.25)
    assert mid.factor_breakdown.usp_score == pytest.approx(0.5)
    assert mid.decision_score == pytest.approx(0.3875)
    assert mid.recommendation == EquityRecommendationAction.HOLD

    # LAGGARD ranks last (0.0) across all factors, USP2=0.2, USP3=0.2 (1.20 > 0.65), BaselineHealth=0.0
    lag = by_t["LAGGARD"]
    assert lag.factor_breakdown.baseline_health == pytest.approx(0.0)
    assert lag.decision_score == pytest.approx(0.0)
    assert lag.recommendation == EquityRecommendationAction.SELL


def test_macro_overlay_weight_table_including_conflict() -> None:
    """Conflict (MacroHV=1, MacroRO=1) must resolve to defensive High-vol weights."""
    assert resolve_macro_decision_weights(MacroRegimeFlags(macro_hv=0, macro_ro=0)) == (0.45, 0.45, 0.10)
    assert resolve_macro_decision_weights(MacroRegimeFlags(macro_hv=1, macro_ro=0)) == (0.45, 0.35, 0.20)
    assert resolve_macro_decision_weights(MacroRegimeFlags(macro_hv=0, macro_ro=1)) == (0.40, 0.50, 0.10)
    assert resolve_macro_decision_weights(MacroRegimeFlags(macro_hv=1, macro_ro=1)) == (0.45, 0.35, 0.20)


def test_peer_group_uses_sector_when_at_least_20_and_universe_otherwise() -> None:
    """Section 2.1: use sector peer set if N >= 20, else fallback to full universe."""
    stocks = [
        _make_full_stock(
            f"IT_{i}",
            "IT",
            roe=0.10 + i * 0.01,
            rev_growth=0.05 + i * 0.005,
            margin=0.15,
            rnd=0.02,
            de=0.3,
            rev_yoy=0.05,
            eps_yoy=0.05,
            om_q0=0.15,
            om_change=0.01,
            ret_1m=0.01,
            ret_3m=0.03,
            ret_6m=0.06,
        )
        for i in range(20)
    ]
    stocks.append(
        _make_full_stock(
            "SOLO_ENERGY",
            "ENERGY",
            roe=0.05,
            rev_growth=0.02,
            margin=0.10,
            rnd=None,
            de=0.4,
            rev_yoy=0.02,
            eps_yoy=0.02,
            om_q0=0.10,
            om_change=0.0,
            ret_1m=0.0,
            ret_3m=0.0,
            ret_6m=0.0,
        )
    )
    resp = score_equity_universe(
        EquityScoringRequest(
            as_of_date=date(2026, 6, 30),
            stocks=stocks,
            macro_flags=MacroRegimeFlags(macro_hv=0, macro_ro=0),
        )
    )
    by_t = {r.ticker: r for r in resp.results}
    assert by_t["IT_0"].peer_scope_used == PeerGroupScope.SECTOR
    assert by_t["IT_0"].peer_group_size == 20
    assert by_t["SOLO_ENERGY"].peer_scope_used == PeerGroupScope.UNIVERSE
    assert by_t["SOLO_ENERGY"].peer_group_size == 21


def test_raw_price_series_derivations_zero_denominators_and_missing_imputation() -> None:
    """Derive 252d price returns/MA50/Vol/Sharpe/Sortino/MDD and guard non-positive denominators."""
    # 253 monotonically rising daily prices => 252 positive returns (~+0.1%/day)
    prices = [100.0 * (1.001 ** i) for i in range(253)]
    stock_good = EquityStockInput(
        ticker="RISER",
        sector="IT",
        prices=EquityPriceSeriesInput(adjusted_close_prices=prices),
        fundamentals=EquityFundamentalPointInTimeInput(
            net_income_latest=20.0,
            equity_latest=100.0,
            revenue_latest=200.0,
            revenue_1y_ago=160.0,
            operating_profit_latest=40.0,
            rnd_expense_latest=10.0,
            debt_latest=25.0,
            enterprise_value=300.0,
            ebitda_latest=50.0,
            free_cash_flow_latest=15.0,
            market_cap=250.0,
            eps_latest=5.0,
        ),
        quarterly=EquityQuarterlyPointInTimeInput(
            revenue_q0=55.0,
            revenue_q_minus_4=50.0,
            eps_q0=1.5,
            eps_q_minus_4=1.2,
            operating_profit_q0=11.0,
            operating_profit_q_minus_4=9.0,
        ),
        usp=EquityUspInput(last_3y_net_incomes=[10.0, 15.0, 20.0]),
    )
    stock_zero_denom = EquityStockInput(
        ticker="ZERODEN",
        sector="IT",
        prices=EquityPriceSeriesInput(adjusted_close_prices=[100.0, 101.0, 102.0]),
        fundamentals=EquityFundamentalPointInTimeInput(
            net_income_latest=10.0,
            equity_latest=0.0,  # zero equity -> ROE/DE omitted, not inf/crash
            revenue_latest=0.0,  # zero revenue -> margin omitted
            revenue_1y_ago=0.0,  # zero prior rev -> rev_growth omitted
            operating_profit_latest=5.0,
            eps_latest=-1.0,  # negative EPS -> P/E omitted
            ebitda_latest=0.0,  # zero EBITDA -> EV/EBITDA omitted
        ),
        quarterly=EquityQuarterlyPointInTimeInput(
            revenue_q0=10.0,
            revenue_q_minus_4=0.0,
            eps_q0=1.0,
            eps_q_minus_4=-0.5,
        ),
    )

    resp = score_equity_universe(
        EquityScoringRequest(
            as_of_date=date(2026, 6, 30),
            stocks=[stock_good, stock_zero_denom],
            macro_flags=MacroRegimeFlags(macro_hv=0, macro_ro=1),
        )
    )
    by_t = {r.ticker: r for r in resp.results}
    good = by_t["RISER"]
    assert good.derived_fields.returns_1m == pytest.approx(1.001**21 - 1.0, abs=1e-6)
    assert good.derived_fields.returns_6m == pytest.approx(1.001**126 - 1.0, abs=1e-6)
    assert good.derived_fields.roe == pytest.approx(0.20)
    assert good.derived_fields.rev_growth == pytest.approx(0.25)
    assert good.derived_fields.de_ratio == pytest.approx(0.25)
    assert good.derived_fields.trend_filter == 1

    bad = by_t["ZERODEN"]
    assert bad.derived_fields.roe is None
    assert bad.derived_fields.rev_growth is None
    assert bad.derived_fields.profit_margin is None
    assert bad.derived_fields.pe_ratio is None
    assert bad.derived_fields.ev_to_ebitda is None
    assert bad.validity_status == ValidityStatus.MISSING_INPUT
    assert 0.0 <= bad.decision_score <= 1.0


def test_point_in_time_lookahead_rejected() -> None:
    """Reject filing/snapshot dates strictly after request.as_of_date."""
    req = EquityScoringRequest(
        as_of_date=date(2026, 6, 30),
        stocks=[
            EquityStockInput(
                ticker="FUTURECO",
                sector="IT",
                available_as_of=date(2026, 7, 1),
            )
        ],
        macro_flags=MacroRegimeFlags(macro_hv=0, macro_ro=0),
    )
    with pytest.raises(FinancialValidationError, match="Point-in-time violation"):
        score_equity_universe(req)


def test_churn_control_requires_score_delta_over_0_10_or_14_days() -> None:
    """Section 7.2: small delta < 14 days preserves previous action; >= 14 days or > 0.10 updates."""
    base_kwargs = dict(
        sector="IT",
        roe=0.30,
        rev_growth=0.25,
        margin=0.25,
        rnd=0.10,
        de=0.1,
        rev_yoy=0.20,
        eps_yoy=0.25,
        om_q0=0.20,
        om_change=0.05,
        ret_1m=0.10,
        ret_3m=0.20,
        ret_6m=0.30,
        vol=0.15,
    )
    as_of = date(2026, 6, 30)
    # Score will be 1.0 (BUY). If prev_score=0.95 (delta=0.05 <= 0.10) and prev_date=5 days ago (< 14d), hold HOLD!
    s_hold = _make_full_stock("CHURN_LOCKED", **base_kwargs).model_copy(
        update={
            "previous_state": EquityChurnStateInput(
                previous_decision_score=0.95,
                previous_recommendation=EquityRecommendationAction.HOLD,
                previous_date=as_of - timedelta(days=5),
            )
        }
    )
    s_elapsed = _make_full_stock("TIME_UNLOCKED", **base_kwargs).model_copy(
        update={
            "previous_state": EquityChurnStateInput(
                previous_decision_score=0.95,
                previous_recommendation=EquityRecommendationAction.HOLD,
                previous_date=as_of - timedelta(days=14),
            )
        }
    )
    s_delta = _make_full_stock("DELTA_UNLOCKED", **base_kwargs).model_copy(
        update={
            "previous_state": EquityChurnStateInput(
                previous_decision_score=0.65,
                previous_recommendation=EquityRecommendationAction.HOLD,
                previous_date=as_of - timedelta(days=2),
            )
        }
    )
    weak_peers = [
        _make_full_stock(
            f"WEAK_PEER_{idx}",
            sector="IT",
            roe=-0.10 - idx * 0.01,
            rev_growth=-0.15,
            margin=-0.05,
            rnd=0.0,
            de=2.0,
            rev_yoy=-0.10,
            eps_yoy=-0.20,
            om_q0=-0.05,
            om_change=-0.05,
            ret_1m=-0.10,
            ret_3m=-0.20,
            ret_6m=-0.30,
            vol=0.50,
            above_ma50=False,
            prof_years=0,
        )
        for idx in range(10)
    ]
    resp = score_equity_universe(
        EquityScoringRequest(
            as_of_date=as_of,
            stocks=[s_hold, s_elapsed, s_delta, *weak_peers],
            macro_flags=MacroRegimeFlags(macro_hv=0, macro_ro=0),
        )
    )
    by_t = {r.ticker: r for r in resp.results}
    assert by_t["CHURN_LOCKED"].raw_recommendation == EquityRecommendationAction.BUY
    assert by_t["CHURN_LOCKED"].recommendation == EquityRecommendationAction.HOLD
    assert by_t["CHURN_LOCKED"].churn_override_applied is True

    assert by_t["TIME_UNLOCKED"].recommendation == EquityRecommendationAction.BUY
    assert by_t["TIME_UNLOCKED"].churn_override_applied is False

    assert by_t["DELTA_UNLOCKED"].recommendation == EquityRecommendationAction.BUY
    assert by_t["DELTA_UNLOCKED"].churn_override_applied is False


def test_modified_extensions_ic_weights_value_usp_star_and_regime_final_score() -> None:
    """Verify IC/RankIC factor weights, ValueScore, sector-conditional USP*, and FinalScore^(r)."""
    # 1. Empirical IC/RankIC: ROEScore positively predicts forward excess returns stably; RiskScore noisy
    obs = [
        FactorEfficacyObservation(
            evaluation_date=date(2026, 4, 30),
            factor_scores_by_ticker={
                "A": {"ROEScore": 0.9, "RiskScore": 0.2},
                "B": {"ROEScore": 0.5, "RiskScore": 0.9},
                "C": {"ROEScore": 0.1, "RiskScore": 0.5},
            },
            forward_excess_returns_by_ticker={"A": 0.12, "B": 0.04, "C": -0.05},
        ),
        FactorEfficacyObservation(
            evaluation_date=date(2026, 5, 31),
            factor_scores_by_ticker={
                "A": {"ROEScore": 0.85, "RiskScore": 0.8},
                "B": {"ROEScore": 0.45, "RiskScore": 0.1},
                "C": {"ROEScore": 0.15, "RiskScore": 0.6},
            },
            forward_excess_returns_by_ticker={"A": 0.10, "B": 0.03, "C": -0.06},
        ),
    ]
    report, weights, issues = compute_factor_predictive_weights(obs)
    assert not issues
    assert sum(weights.values()) == pytest.approx(1.0, abs=1e-5)
    assert weights["ROEScore"] > weights["RiskScore"]

    # 2. Index curve triggering LowVol-UpTrend (steady upward trend, low vol/dd)
    idx_prices = [1000.0 * (1.0008 ** i) for i in range(210)]

    s1 = EquityStockInput(
        ticker="TECH_LEADER",
        sector="TECH",
        prices=EquityPriceSeriesInput(
            current_price=150.0,
            ma50=120.0,
            ret_1m=0.05,
            ret_3m=0.15,
            ret_6m=0.30,
            ret_12m=0.40,
            annualized_volatility_1y=0.14,
            sharpe_ratio=1.8,
            sortino_ratio=2.4,
            max_drawdown_1y=0.08,
        ),
        fundamentals=EquityFundamentalPointInTimeInput(
            roe=0.30,
            rev_growth_yoy=0.25,
            profit_margin=0.22,
            rnd_intensity=0.08,
            debt_to_equity=0.15,
            pe_ratio=15.0,
            ev_to_ebitda=10.0,
            fcf_yield=0.06,
        ),
        quarterly=EquityQuarterlyPointInTimeInput(
            rev_yoy=0.20, eps_yoy=0.25, margin_level_q0=0.22, margin_change_yoy=0.03
        ),
        usp=EquityUspInput(
            profitable_years_last_3=3,
            usp_strength=0.9,
            replace_score=0.8,
            dur_roic_score=0.9,
            dur_margin_score=0.8,
            patents_score=1.0,
        ),
    )
    s2 = EquityStockInput(
        ticker="UTIL_EXPENSIVE",
        sector="UTILITIES",
        prices=EquityPriceSeriesInput(
            current_price=95.0,
            ma50=100.0,
            ret_1m=-0.02,
            ret_3m=-0.03,
            ret_6m=-0.05,
            ret_12m=0.02,
            annualized_volatility_1y=0.25,
            sharpe_ratio=0.3,
            sortino_ratio=0.4,
            max_drawdown_1y=0.22,
        ),
        fundamentals=EquityFundamentalPointInTimeInput(
            roe=0.10,
            rev_growth_yoy=0.05,
            profit_margin=0.12,
            rnd_intensity=0.0,
            debt_to_equity=1.0,
            pe_ratio=35.0,
            ev_to_ebitda=20.0,
            fcf_yield=0.01,
        ),
        quarterly=EquityQuarterlyPointInTimeInput(
            rev_yoy=0.04, eps_yoy=0.02, margin_level_q0=0.12, margin_change_yoy=-0.01
        ),
        usp=EquityUspInput(
            profitable_years_last_3=3,
            usp_strength=0.6,
            replace_score=0.7,
            dur_roic_score=0.5,
            dur_margin_score=0.7,
            patents_score=0.0,  # Ignored for non-innovation sector!
        ),
    )

    policy = EquityScoringPolicyConfig(
        winsor_quantile=0.05,
        shrinkage_k=2.0,
        innovation_sectors=["TECH"],
        sector_de_thresholds={"TECH": 0.5, "UTILITIES": 1.2},
        sector_usp_weights={
            "TECH": SectorUspWeights(w_strength=0.4, w_replaceability=0.2, w_durability=0.4),
            "UTILITIES": SectorUspWeights(w_strength=0.3, w_replaceability=0.4, w_durability=0.3),
        },
        momentum_horizon_weights=MomentumHorizonWeights(
            w_1m=0.15, w_3m=0.35, w_6m=0.35, w_12m=0.15
        ),
        regime_group_weights={
            EquityMarketRegime.LOW_VOL_UPTREND: RegimeFactorGroupWeights(
                w_fundamental=0.25,
                w_momentum=0.30,
                w_risk=0.15,
                w_value=0.15,
                w_usp=0.15,
            )
        },
    )

    resp = score_equity_universe(
        EquityScoringRequest(
            as_of_date=date(2026, 6, 30),
            stocks=[s1, s2],
            macro_flags=MacroRegimeFlags(macro_hv=0, macro_ro=1),
            policy=policy,
            market_context=EquityMarketContextInput(
                index_prices=idx_prices,
                sigma_low=0.15,
                sigma_high=0.30,
                dd_mild=0.10,
                dd_severe=0.20,
            ),
            historical_factor_windows=obs,
        )
    )
    assert resp.regime_classified == EquityMarketRegime.LOW_VOL_UPTREND
    by_t = {r.ticker: r for r in resp.results}

    tech = by_t["TECH_LEADER"].factor_breakdown
    util = by_t["UTIL_EXPENSIVE"].factor_breakdown
    # TECH durability = (0.9+0.8+1.0)/3 = 0.9; USP* = 0.4*0.9 + 0.2*0.8 + 0.4*0.9 = 0.88
    assert tech.usp_score_star == pytest.approx(0.88)
    # UTILITIES non-innovation ignores patents_score=0 -> durability = (0.5+0.7)/2 = 0.6;
    # USP* = 0.3*0.6 + 0.4*0.7 + 0.3*0.6 = 0.18 + 0.28 + 0.18 = 0.64
    assert util.usp_score_star == pytest.approx(0.64)
    assert tech.value_score is not None and util.value_score is not None
    assert tech.value_score > util.value_score
    assert tech.optimized_weighted_score is not None
    assert tech.final_score_regime is not None and util.final_score_regime is not None
    assert tech.final_score_regime > util.final_score_regime
