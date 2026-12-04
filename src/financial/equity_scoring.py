"""Multi-Factor Equity Scoring & Regime-Aware Extension Engine.

Implements:
- Base engine (`finance/wealth_vault_app (3) (1).pdf` Sections 1-8):
  Point-in-time price/fundamental/quarterly derivations, peer selection (`N >= 20`
  sector fallback to universe), percentile ranking, neutral `0.5` missing-input rule,
  `FundamentalScore`, `QuarterlyScore`, `MomentumScore` (with MA50 filter),
  `RiskScore`, `USPScore`, `BaselineHealth`, `BusinessQualityScore`,
  macro overlay `(MacroHV, MacroRO)`, `FundamentalComposite`, `DecisionScore`,
  and `BUY`/`HOLD`/`SELL` mapping with 14-day / `0.10` churn control.
- Production-grade extension (`finance/wealth_vault_app_modified).pdf` Sections 1-6):
  Winsorized-shrinkage percentile scoring, IC/RankIC stability-adjusted factor
  weights & `OptimizedWeightedScore`, medium-term `MomentumScore*`,
  sector-relative `ValueScore`, sector-conditional `USPScore*`, and 4-regime
  `FinalScore^(r)` reusing `src.risk`.
"""

from __future__ import annotations

import math
from typing import Mapping, Optional, Sequence

from src.financial.enums import IssueSeverity, ValidityStatus
from src.financial.equity_enums import EquityRecommendationAction, PeerGroupScope
from src.financial.equity_schemas import (
    EquityDerivedFieldsOutput,
    EquityFactorBreakdown,
    EquityMacroWeightsOutput,
    EquityScoringPolicyConfig,
    EquityScoringRequest,
    EquityScoringResponse,
    EquityStockInput,
    EquityStockScoreResult,
    FactorEfficacyObservation,
    FactorPredictiveEfficacy,
    MacroRegimeFlags,
)
from src.financial.exceptions import FinancialValidationError
from src.financial.schemas import ValidationIssue
from src.risk import (
    EquityMarketRegime,
    RegimeThresholds,
    RiskValidationError,
    classify_market_regime,
    compute_annualized_volatility,
    compute_max_drawdown,
    compute_sharpe_ratio,
    compute_simple_returns,
    compute_sortino_ratio,
)

_TRADING_DAYS_YEAR = 252
_W_1D = 1
_W_1W = 5
_W_1M = 21
_W_3M = 63
_W_6M = 126
_W_12M = 252


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _round6(value: float) -> float:
    return _clean_zero(round(float(value), 6))


def _clamp01(value: float) -> float:
    return _clean_zero(min(1.0, max(0.0, float(value))))


def _cumulative_return(returns: Sequence[float], window: int) -> Optional[float]:
    if len(returns) < window:
        return None
    acc = 1.0
    for r in returns[-window:]:
        acc *= 1.0 + r
    return acc - 1.0


def _average_ranks(values: Sequence[float]) -> list[float]:
    """Assign average ordinal ranks in [1, N] for tie handling (ascending)."""
    n = len(values)
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = ((i + 1) + (j + 1)) / 2.0
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def _pearson_corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    dx = [x - mx for x in xs]
    dy = [y - my for y in ys]
    vx = sum(a * a for a in dx)
    vy = sum(b * b for b in dy)
    if vx <= 0.0 or vy <= 0.0:
        return None
    denom = math.sqrt(vx * vy)
    if denom <= 0.0:
        return None
    cov = sum(a * b for a, b in zip(dx, dy))
    return max(-1.0, min(1.0, cov / denom))


def _spearman_corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    if len(xs) < 2 or len(xs) != len(ys):
        return None
    return _pearson_corr(_average_ranks(xs), _average_ranks(ys))


def _sample_std(values: Sequence[float]) -> Optional[float]:
    n = len(values)
    if n < 2:
        return None
    mean = sum(values) / n
    var = sum((v - mean) ** 2 for v in values) / (n - 1)
    return math.sqrt(var)


def resolve_macro_decision_weights(flags: MacroRegimeFlags) -> tuple[float, float, float]:
    """Return `(w_F, w_M, w_R)` from `(MacroHV, MacroRO)` per Section 5.1.

    In the conflict state (`MacroHV=1, MacroRO=1`), defaults to defensive High-vol.
    """
    if flags.macro_hv == 1:
        return (0.45, 0.35, 0.20)
    if flags.macro_ro == 1:
        return (0.40, 0.50, 0.10)
    return (0.45, 0.45, 0.10)


def map_equity_action(decision_score: float) -> EquityRecommendationAction:
    """Map DecisionScore in [0, 1] to `BUY`/`HOLD`/`SELL` per Section 7.1."""
    if decision_score > 0.70:
        return EquityRecommendationAction.BUY
    if decision_score < 0.35:
        return EquityRecommendationAction.SELL
    return EquityRecommendationAction.HOLD


def compute_factor_predictive_weights(
    observations: Sequence[FactorEfficacyObservation],
    *,
    alpha1: float = 0.45,
    alpha2: float = 0.45,
    alpha3: float = 0.10,
    epsilon: float = 1e-6,
) -> tuple[list[FactorPredictiveEfficacy], dict[str, float], list[ValidationIssue]]:
    """Compute stability-adjusted IC / RankIC factor weights (`modified` §2.2-2.4)."""
    issues: list[ValidationIssue] = []
    if len(observations) < 2:
        issues.append(
            ValidationIssue(
                code="EQUITY_IC_INSUFFICIENT_HISTORY",
                status=ValidityStatus.MISSING_INPUT,
                severity=IssueSeverity.MEDIUM,
                message=(
                    "At least 2 historical factor snapshots are required to estimate "
                    "rolling IC/RankIC volatility (L - 1 denominator)."
                ),
                field_names=["historical_factor_windows"],
            )
        )
        return [], {}, issues

    factor_names = sorted(
        {
            fname
            for obs in observations
            for scores in obs.factor_scores_by_ticker.values()
            for fname in scores.keys()
        }
    )
    if not factor_names:
        return [], {}, issues

    raw_strengths: dict[str, float] = {}
    stats_rows: list[dict[str, Optional[float] | str]] = []

    for fname in factor_names:
        ic_series: list[float] = []
        rank_ic_series: list[float] = []
        pooled_scores: list[float] = []
        pooled_rets: list[float] = []

        for obs in observations:
            xs: list[float] = []
            ys: list[float] = []
            for ticker, fwd_ret in obs.forward_excess_returns_by_ticker.items():
                score_map = obs.factor_scores_by_ticker.get(ticker)
                if score_map is not None and fname in score_map:
                    xs.append(float(score_map[fname]))
                    ys.append(float(fwd_ret))
                    pooled_scores.append(float(score_map[fname]))
                    pooled_rets.append(float(fwd_ret))
            ic_val = _pearson_corr(xs, ys)
            ric_val = _spearman_corr(xs, ys)
            if ic_val is not None:
                ic_series.append(ic_val)
            if ric_val is not None:
                rank_ic_series.append(ric_val)

        mean_ic = sum(ic_series) / len(ic_series) if len(ic_series) >= 2 else None
        std_ic = _sample_std(ic_series) if len(ic_series) >= 2 else None
        mean_ric = (
            sum(rank_ic_series) / len(rank_ic_series) if len(rank_ic_series) >= 2 else None
        )
        std_ric = _sample_std(rank_ic_series) if len(rank_ic_series) >= 2 else None
        pooled_corr = _pearson_corr(pooled_scores, pooled_rets)
        abs_rho = abs(pooled_corr) if pooled_corr is not None else None

        term1 = (
            alpha1 * (abs(mean_ic) / (std_ic + epsilon))
            if (mean_ic is not None and std_ic is not None)
            else 0.0
        )
        term2 = (
            alpha2 * (abs(mean_ric) / (std_ric + epsilon))
            if (mean_ric is not None and std_ric is not None)
            else 0.0
        )
        term3 = alpha3 * abs_rho if abs_rho is not None else 0.0
        phi = max(0.0, term1 + term2 + term3)
        raw_strengths[fname] = phi
        stats_rows.append(
            {
                "factor_name": fname,
                "mean_ic": _round6(mean_ic) if mean_ic is not None else None,
                "ic_std": _round6(std_ic) if std_ic is not None else None,
                "mean_rank_ic": _round6(mean_ric) if mean_ric is not None else None,
                "rank_ic_std": _round6(std_ric) if std_ric is not None else None,
                "pooled_abs_corr": _round6(abs_rho) if abs_rho is not None else None,
                "predictive_strength": _round6(phi),
            }
        )

    total_strength = sum(raw_strengths.values())
    if total_strength <= 0.0:
        issues.append(
            ValidationIssue(
                code="EQUITY_IC_ZERO_STRENGTH",
                status=ValidityStatus.NOT_INTERPRETABLE,
                severity=IssueSeverity.MEDIUM,
                message=(
                    "Sum of predictive factor strengths is 0; empirical factor weights "
                    "cannot be normalized without fabricated weights."
                ),
                field_names=["historical_factor_windows"],
            )
        )
        report = [
            FactorPredictiveEfficacy(weight=0.0, **row)  # type: ignore[arg-type]
            for row in stats_rows
        ]
        return report, {}, issues

    weights = {fname: raw_strengths[fname] / total_strength for fname in factor_names}
    report = [
        FactorPredictiveEfficacy(
            weight=_round6(weights[str(row["factor_name"])]),
            **row,  # type: ignore[arg-type]
        )
        for row in stats_rows
    ]
    return report, {k: _round6(v) for k, v in weights.items()}, issues


def _winsorized_shrinkage_scores(
    values_by_ticker: Mapping[str, Optional[float]],
    peer_tickers_by_ticker: Mapping[str, list[str]],
    sector_by_ticker: Mapping[str, str],
    *,
    higher_is_better: bool,
    winsor_quantile: float,
    shrinkage_k: float,
) -> tuple[dict[str, float], dict[str, bool]]:
    """Compute cross-sectional percentile scores on `[0, 1]` with `0.5` missing fallback."""
    pct_winsor: dict[str, float] = {}
    is_missing: dict[str, bool] = {}

    for ticker, peer_tickers in peer_tickers_by_ticker.items():
        own_val = values_by_ticker.get(ticker)
        if own_val is None:
            pct_winsor[ticker] = 0.5
            is_missing[ticker] = True
            continue

        is_missing[ticker] = False
        valid_peers = [
            (pt, float(values_by_ticker[pt]) if higher_is_better else -float(values_by_ticker[pt]))  # type: ignore[arg-type]
            for pt in peer_tickers
            if values_by_ticker.get(pt) is not None
        ]
        m = len(valid_peers)
        if m <= 1:
            pct_winsor[ticker] = 0.5
            continue

        ordered_vals = [pair[1] for pair in valid_peers]
        if min(ordered_vals) == max(ordered_vals):
            pct_winsor[ticker] = 0.5
            continue

        ranks = _average_ranks(ordered_vals)
        rank_map = {valid_peers[idx][0]: ranks[idx] for idx in range(m)}
        raw_rank = rank_map[ticker]
        if winsor_quantile > 0.0:
            r_low = 1.0 + winsor_quantile * (m - 1.0)
            r_high = m - winsor_quantile * (m - 1.0)
            clipped_rank = min(max(raw_rank, r_low), r_high)
        else:
            clipped_rank = raw_rank
        pct_winsor[ticker] = _clamp01((clipped_rank - 1.0) / (m - 1.0))

    if shrinkage_k <= 0.0:
        return pct_winsor, is_missing

    # Empirical-Bayes shrinkage toward sector mean of non-missing scores (`modified` Eq. 4-6)
    sector_vals: dict[str, list[float]] = {}
    for ticker, score in pct_winsor.items():
        if not is_missing[ticker]:
            sector_vals.setdefault(sector_by_ticker[ticker], []).append(score)

    shrunk: dict[str, float] = {}
    for ticker, base_score in pct_winsor.items():
        if is_missing[ticker]:
            shrunk[ticker] = 0.5
            continue
        sec_scores = sector_vals.get(sector_by_ticker[ticker], [])
        n_s = len(sec_scores)
        if n_s == 0:
            shrunk[ticker] = base_score
            continue
        lam = shrinkage_k / (shrinkage_k + n_s)
        sec_mean = sum(sec_scores) / n_s
        shrunk[ticker] = _clamp01((1.0 - lam) * base_score + lam * sec_mean)
    return shrunk, is_missing


def _derive_stock_raw_fields(
    stock: EquityStockInput,
    *,
    policy: EquityScoringPolicyConfig,
    risk_free_rate_annual: float,
) -> tuple[EquityDerivedFieldsOutput, list[ValidationIssue]]:
    """Derive raw price, fundamental, quarterly, and USP metrics with denominator guards."""
    issues: list[ValidationIssue] = []
    p = stock.prices
    f = stock.fundamentals
    q = stock.quarterly
    u = stock.usp

    current_price = p.current_price
    ma50 = p.ma50
    ret_1d = p.ret_1d
    ret_1w = p.ret_1w
    ret_1m = p.ret_1m
    ret_3m = p.ret_3m
    ret_6m = p.ret_6m
    ret_12m = p.ret_12m
    vol_1y = p.annualized_volatility_1y
    sharpe = p.sharpe_ratio
    sortino = p.sortino_ratio
    mdd_1y = p.max_drawdown_1y

    if p.adjusted_close_prices:
        closes = p.adjusted_close_prices
        if current_price is None:
            current_price = closes[-1]
        if ma50 is None and len(closes) >= 50:
            ma50 = sum(closes[-50:]) / 50.0
        returns = compute_simple_returns(closes)
        if ret_1d is None:
            ret_1d = _cumulative_return(returns, _W_1D)
        if ret_1w is None:
            ret_1w = _cumulative_return(returns, _W_1W)
        if ret_1m is None:
            ret_1m = _cumulative_return(returns, _W_1M)
        if ret_3m is None:
            ret_3m = _cumulative_return(returns, _W_3M)
        if ret_6m is None:
            ret_6m = _cumulative_return(returns, _W_6M)
        if ret_12m is None:
            ret_12m = _cumulative_return(returns, _W_12M)

        if len(returns) >= _TRADING_DAYS_YEAR:
            trailing_rets = returns[-_TRADING_DAYS_YEAR:]
            trailing_prices = closes[-(_TRADING_DAYS_YEAR + 1) :]
            if vol_1y is None:
                vol_1y = compute_annualized_volatility(
                    trailing_rets, trading_days=_TRADING_DAYS_YEAR
                )
            rf_series: Optional[list[float]] = None
            if risk_free_rate_annual != 0.0:
                daily_rf = (1.0 + risk_free_rate_annual) ** (1.0 / _TRADING_DAYS_YEAR) - 1.0
                rf_series = [daily_rf] * len(trailing_rets)
            if sharpe is None:
                try:
                    sharpe = compute_sharpe_ratio(
                        trailing_rets,
                        risk_free_returns=rf_series,
                        trading_days=_TRADING_DAYS_YEAR,
                    )
                except RiskValidationError:
                    sharpe = None
            if sortino is None:
                try:
                    sortino = compute_sortino_ratio(
                        trailing_rets,
                        risk_free_returns=rf_series,
                        trading_days=_TRADING_DAYS_YEAR,
                    )
                except RiskValidationError:
                    sortino = None
            if mdd_1y is None:
                mdd_1y = compute_max_drawdown(trailing_prices)
        else:
            issues.append(
                ValidationIssue(
                    code="EQUITY_PRICE_INSUFFICIENT_1Y_HISTORY",
                    status=ValidityStatus.LOW_CONFIDENCE,
                    severity=IssueSeverity.LOW,
                    message=(
                        f"{stock.ticker}: adjusted_close_prices has {len(closes)} points "
                        "(253 needed for full 1Y 252-return risk/return derivations)."
                    ),
                    field_names=["prices.adjusted_close_prices"],
                )
            )

    momentum_raw: Optional[float] = None
    if ret_1m is not None and ret_3m is not None and ret_6m is not None:
        momentum_raw = 0.2 * ret_1m + 0.4 * ret_3m + 0.4 * ret_6m

    trend_filter: Optional[int] = None
    if current_price is not None and ma50 is not None:
        trend_filter = 1 if current_price > ma50 else 0

    # Annual/TTM Fundamentals (§1.2 + modified §4.1)
    roe = f.roe
    if roe is None and f.net_income_latest is not None and f.equity_latest is not None:
        if f.equity_latest > 0.0:
            roe = f.net_income_latest / f.equity_latest
        else:
            issues.append(
                ValidationIssue(
                    code="EQUITY_ROE_NON_POSITIVE_EQUITY",
                    status=ValidityStatus.NOT_INTERPRETABLE,
                    severity=IssueSeverity.MEDIUM,
                    message=f"{stock.ticker}: equity_latest <= 0; ROE omitted.",
                    field_names=["fundamentals.equity_latest"],
                )
            )

    rev_growth = f.rev_growth_yoy
    if rev_growth is None and f.revenue_latest is not None and f.revenue_1y_ago is not None:
        if f.revenue_1y_ago > 0.0:
            rev_growth = (f.revenue_latest - f.revenue_1y_ago) / f.revenue_1y_ago
        else:
            issues.append(
                ValidationIssue(
                    code="EQUITY_REV_GROWTH_NON_POSITIVE_BASE",
                    status=ValidityStatus.NOT_INTERPRETABLE,
                    severity=IssueSeverity.MEDIUM,
                    message=f"{stock.ticker}: revenue_1y_ago <= 0; RevGrowth omitted.",
                    field_names=["fundamentals.revenue_1y_ago"],
                )
            )

    profit_margin = f.profit_margin
    if profit_margin is None and f.operating_profit_latest is not None and f.revenue_latest is not None:
        if f.revenue_latest > 0.0:
            profit_margin = f.operating_profit_latest / f.revenue_latest
        else:
            issues.append(
                ValidationIssue(
                    code="EQUITY_MARGIN_NON_POSITIVE_REVENUE",
                    status=ValidityStatus.NOT_INTERPRETABLE,
                    severity=IssueSeverity.MEDIUM,
                    message=f"{stock.ticker}: revenue_latest <= 0; ProfitMargin omitted.",
                    field_names=["fundamentals.revenue_latest"],
                )
            )

    rnd_intensity = f.rnd_intensity
    if rnd_intensity is None and f.rnd_expense_latest is not None and f.revenue_latest is not None:
        if f.revenue_latest > 0.0:
            rnd_intensity = f.rnd_expense_latest / f.revenue_latest

    de_ratio = f.debt_to_equity
    if de_ratio is None and f.debt_latest is not None and f.equity_latest is not None:
        if f.equity_latest > 0.0:
            de_ratio = f.debt_latest / f.equity_latest
        else:
            issues.append(
                ValidationIssue(
                    code="EQUITY_DE_NON_POSITIVE_EQUITY",
                    status=ValidityStatus.NOT_INTERPRETABLE,
                    severity=IssueSeverity.MEDIUM,
                    message=f"{stock.ticker}: equity_latest <= 0; D/E omitted.",
                    field_names=["fundamentals.equity_latest"],
                )
            )

    pe_ratio = f.pe_ratio
    if pe_ratio is None and current_price is not None and f.eps_latest is not None:
        if f.eps_latest > 0.0:
            pe_ratio = current_price / f.eps_latest

    ev_to_ebitda = f.ev_to_ebitda
    if ev_to_ebitda is None and f.enterprise_value is not None and f.ebitda_latest is not None:
        if f.ebitda_latest > 0.0:
            ev_to_ebitda = f.enterprise_value / f.ebitda_latest

    fcf_yield = f.fcf_yield
    if fcf_yield is None and f.free_cash_flow_latest is not None and f.market_cap is not None:
        if f.market_cap > 0.0:
            fcf_yield = f.free_cash_flow_latest / f.market_cap

    # Quarterly derivations (§1.3 Eqs. 16-20)
    rev_yoy = q.rev_yoy
    if rev_yoy is None and q.revenue_q0 is not None and q.revenue_q_minus_4 is not None:
        if q.revenue_q_minus_4 > 0.0:
            rev_yoy = (q.revenue_q0 - q.revenue_q_minus_4) / q.revenue_q_minus_4

    eps_yoy = q.eps_yoy
    if eps_yoy is None and q.eps_q0 is not None and q.eps_q_minus_4 is not None:
        if q.eps_q_minus_4 > 0.0:
            eps_yoy = (q.eps_q0 - q.eps_q_minus_4) / q.eps_q_minus_4

    om_q0 = q.margin_level_q0
    if om_q0 is None and q.operating_profit_q0 is not None and q.revenue_q0 is not None:
        if q.revenue_q0 > 0.0:
            om_q0 = q.operating_profit_q0 / q.revenue_q0

    om_q4: Optional[float] = None
    if q.operating_profit_q_minus_4 is not None and q.revenue_q_minus_4 is not None:
        if q.revenue_q_minus_4 > 0.0:
            om_q4 = q.operating_profit_q_minus_4 / q.revenue_q_minus_4

    margin_change_yoy = q.margin_change_yoy
    if margin_change_yoy is None and om_q0 is not None and om_q4 is not None:
        margin_change_yoy = om_q0 - om_q4

    # Base USP2 & USP3 (§1.4)
    usp2: Optional[float] = None
    if u.profitable_years_last_3 is not None:
        prof_years = u.profitable_years_last_3
        loss_years = 3 - prof_years
        usp2 = 1.0 if loss_years == 0 else (0.5 if loss_years == 1 else 0.2)
    elif u.last_3y_net_incomes is not None and len(u.last_3y_net_incomes) >= 3:
        recent_3 = u.last_3y_net_incomes[-3:]
        loss_years = sum(1 for ni in recent_3 if ni < 0.0)
        usp2 = 1.0 if loss_years == 0 else (0.5 if loss_years == 1 else 0.2)

    usp3: Optional[float] = None
    sector_threshold = policy.sector_de_thresholds.get(stock.sector)
    if de_ratio is not None and sector_threshold is not None:
        if de_ratio <= 0.7 * sector_threshold:
            usp3 = 1.0
        elif de_ratio <= 1.3 * sector_threshold:
            usp3 = 0.5
        else:
            usp3 = 0.2

    derived = EquityDerivedFieldsOutput(
        momentum_raw=_round6(momentum_raw) if momentum_raw is not None else None,
        trend_filter=trend_filter,  # type: ignore[arg-type]
        returns_1m=_round6(ret_1m) if ret_1m is not None else None,
        returns_3m=_round6(ret_3m) if ret_3m is not None else None,
        returns_6m=_round6(ret_6m) if ret_6m is not None else None,
        returns_12m=_round6(ret_12m) if ret_12m is not None else None,
        volatility=_round6(vol_1y) if vol_1y is not None else None,
        sharpe_ratio=_round6(sharpe) if sharpe is not None else None,
        sortino_ratio=_round6(sortino) if sortino is not None else None,
        max_drawdown=_round6(mdd_1y) if mdd_1y is not None else None,
        ma50=_round6(ma50) if ma50 is not None else None,
        current_price=_round6(current_price) if current_price is not None else None,
        roe=_round6(roe) if roe is not None else None,
        rev_growth=_round6(rev_growth) if rev_growth is not None else None,
        profit_margin=_round6(profit_margin) if profit_margin is not None else None,
        rd_intensity=_round6(rnd_intensity) if rnd_intensity is not None else None,
        de_ratio=_round6(de_ratio) if de_ratio is not None else None,
        pe_ratio=_round6(pe_ratio) if pe_ratio is not None else None,
        ev_to_ebitda=_round6(ev_to_ebitda) if ev_to_ebitda is not None else None,
        fcf_yield=_round6(fcf_yield) if fcf_yield is not None else None,
        rev_yoy=_round6(rev_yoy) if rev_yoy is not None else None,
        eps_yoy=_round6(eps_yoy) if eps_yoy is not None else None,
        margin_level=_round6(om_q0) if om_q0 is not None else None,
        margin_change_yoy=_round6(margin_change_yoy) if margin_change_yoy is not None else None,
        usp2=_round6(usp2) if usp2 is not None else None,
        usp3=_round6(usp3) if usp3 is not None else None,
    )
    return derived, issues


def _compute_usp_star(
    stock: EquityStockInput,
    policy: EquityScoringPolicyConfig,
    base_usp_score: float,
) -> Optional[float]:
    """Compute sector-conditional `USPScore*` (`modified` §5.2 Eqs. 39-43)."""
    u = stock.usp
    weights = policy.sector_usp_weights.get(stock.sector)
    if weights is None:
        return None
    if u.usp_strength is None and u.replace_score is None and u.dur_roic_score is None and u.dur_margin_score is None:
        return None

    strength = u.usp_strength if u.usp_strength is not None else 0.5
    replace = u.replace_score if u.replace_score is not None else 0.5
    d_roic = u.dur_roic_score if u.dur_roic_score is not None else 0.5
    d_margin = u.dur_margin_score if u.dur_margin_score is not None else 0.5
    is_innov = (
        stock.is_innovation_sector
        if stock.is_innovation_sector is not None
        else (stock.sector in policy.innovation_sectors)
    )
    if is_innov:
        patents = u.patents_score if u.patents_score is not None else 0.5
        durability = (d_roic + d_margin + patents) / 3.0
    else:
        durability = (d_roic + d_margin) / 2.0

    score_star = (
        weights.w_strength * strength
        + weights.w_replaceability * replace
        + weights.w_durability * durability
    )
    return _clamp01(score_star)


def score_equity_universe(request: EquityScoringRequest) -> EquityScoringResponse:
    """Evaluate a point-in-time universe of stocks using base & extended Multi-Factor specs."""
    as_of = request.as_of_date
    policy = request.policy
    universe_issues: list[ValidationIssue] = []

    # 1. Strict point-in-time enforcement against lookahead bias (§1.2 & §8.2)
    for stock in request.stocks:
        if stock.available_as_of is not None and stock.available_as_of > as_of:
            raise FinancialValidationError(
                f"Point-in-time violation for {stock.ticker}: available_as_of "
                f"({stock.available_as_of}) is after as_of_date ({as_of})."
            )
        if stock.previous_state is not None and stock.previous_state.previous_date > as_of:
            raise FinancialValidationError(
                f"Invalid churn state for {stock.ticker}: previous_date "
                f"({stock.previous_state.previous_date}) is after as_of_date ({as_of})."
            )

    if request.historical_factor_windows:
        for obs in request.historical_factor_windows:
            if obs.evaluation_date > as_of:
                raise FinancialValidationError(
                    f"Point-in-time violation in historical_factor_windows: "
                    f"{obs.evaluation_date} > as_of_date ({as_of})."
                )

    # 2. Classify equity market regime via src.risk if market_context supplied
    regime: Optional[EquityMarketRegime] = None
    reg_vol: Optional[float] = None
    reg_ma_short: Optional[float] = None
    reg_ma_long: Optional[float] = None
    reg_mdd: Optional[float] = None
    if request.market_context is not None:
        mc = request.market_context
        if mc.regime is not None:
            regime = mc.regime
        elif mc.index_prices is not None:
            if any(
                v is None
                for v in (mc.sigma_low, mc.sigma_high, mc.dd_mild, mc.dd_severe)
            ):
                raise FinancialValidationError(
                    "market_context requires explicit sigma_low, sigma_high, dd_mild, "
                    "and dd_severe thresholds when classifying from index_prices."
                )
            try:
                thresholds = RegimeThresholds(
                    sigma_low=mc.sigma_low,  # type: ignore[arg-type]
                    sigma_high=mc.sigma_high,  # type: ignore[arg-type]
                    dd_mild=mc.dd_mild,  # type: ignore[arg-type]
                    dd_severe=mc.dd_severe,  # type: ignore[arg-type]
                )
                assessment = classify_market_regime(mc.index_prices, thresholds)
            except RiskValidationError as exc:
                raise FinancialValidationError(str(exc)) from exc
            regime = assessment.regime
            reg_vol = _round6(assessment.realized_volatility)
            reg_ma_short = _round6(assessment.ma_short)
            reg_ma_long = _round6(assessment.ma_long)
            reg_mdd = _round6(assessment.index_max_drawdown)

    # 3. Empirical factor weights from IC/RankIC if historical windows supplied
    efficacy_report: list[FactorPredictiveEfficacy] = []
    empirical_weights = dict(policy.empirical_factor_weights)
    if request.historical_factor_windows:
        efficacy_report, derived_weights, ic_issues = compute_factor_predictive_weights(
            request.historical_factor_windows,
            alpha1=request.ic_alpha1,
            alpha2=request.ic_alpha2,
            alpha3=request.ic_alpha3,
            epsilon=request.ic_epsilon,
        )
        universe_issues.extend(ic_issues)
        if not empirical_weights and derived_weights:
            empirical_weights = derived_weights

    # 4. Derive raw metrics for every stock in universe
    derived_by_ticker: dict[str, EquityDerivedFieldsOutput] = {}
    issues_by_ticker: dict[str, list[ValidationIssue]] = {}
    sector_by_ticker: dict[str, str] = {}
    tickers_by_sector: dict[str, list[str]] = {}
    all_tickers = [s.ticker for s in request.stocks]

    for stock in request.stocks:
        derived, stock_issues = _derive_stock_raw_fields(
            stock,
            policy=policy,
            risk_free_rate_annual=policy.risk_free_rate_annual,
        )
        derived_by_ticker[stock.ticker] = derived
        issues_by_ticker[stock.ticker] = stock_issues
        sector_by_ticker[stock.ticker] = stock.sector
        tickers_by_sector.setdefault(stock.sector, []).append(stock.ticker)

    # 5. Peer set selection (§2.1: sector if N >= min_sector_peer_size else universe)
    peer_tickers_by_ticker: dict[str, list[str]] = {}
    peer_scope_by_ticker: dict[str, PeerGroupScope] = {}
    for ticker in all_tickers:
        sec_tickers = tickers_by_sector[sector_by_ticker[ticker]]
        if len(sec_tickers) >= policy.min_sector_peer_size:
            peer_tickers_by_ticker[ticker] = sec_tickers
            peer_scope_by_ticker[ticker] = PeerGroupScope.SECTOR
        else:
            peer_tickers_by_ticker[ticker] = all_tickers
            peer_scope_by_ticker[ticker] = PeerGroupScope.UNIVERSE

    # 6. Cross-sectional scoring for all atomic raw metrics
    metric_specs: list[tuple[str, bool]] = [
        ("roe", True),
        ("rev_growth", True),
        ("profit_margin", True),
        ("rd_intensity", True),
        ("rev_yoy", True),
        ("eps_yoy", True),
        ("margin_level", True),
        ("margin_change_yoy", True),
        ("momentum_raw", True),
        ("returns_1m", True),
        ("returns_3m", True),
        ("returns_6m", True),
        ("returns_12m", True),
        ("volatility", False),
        ("sharpe_ratio", True),
        ("sortino_ratio", True),
        ("max_drawdown", False),
        ("pe_ratio", False),
        ("ev_to_ebitda", False),
        ("fcf_yield", True),
    ]

    scored_metrics: dict[str, dict[str, float]] = {}
    missing_metrics: dict[str, dict[str, bool]] = {}
    for field_name, higher_is_better in metric_specs:
        raw_map = {t: getattr(derived_by_ticker[t], field_name) for t in all_tickers}
        scores, missing = _winsorized_shrinkage_scores(
            raw_map,
            peer_tickers_by_ticker,
            sector_by_ticker,
            higher_is_better=higher_is_better,
            winsor_quantile=policy.winsor_quantile,
            shrinkage_k=policy.shrinkage_k,
        )
        scored_metrics[field_name] = scores
        missing_metrics[field_name] = missing

    # 7. Assemble factor composites, regime scores, and churn-controlled actions
    w_f, w_m, w_r = resolve_macro_decision_weights(request.macro_flags)
    results: list[EquityStockScoreResult] = []
    core_required_fields = (
        "roe",
        "rev_growth",
        "profit_margin",
        "rev_yoy",
        "eps_yoy",
        "margin_level",
        "margin_change_yoy",
        "momentum_raw",
        "volatility",
    )

    for stock in request.stocks:
        t = stock.ticker
        d = derived_by_ticker[t]
        stock_issues = list(issues_by_ticker[t])

        roe_score = scored_metrics["roe"][t]
        rev_growth_score = scored_metrics["rev_growth"][t]
        margin_score = scored_metrics["profit_margin"][t]
        rnd_score = scored_metrics["rd_intensity"][t]
        quality_fundamental = (roe_score + rev_growth_score + margin_score) / 3.0
        fundamental_score = _clamp01(0.75 * quality_fundamental + 0.25 * rnd_score)

        rev_yoy_score = scored_metrics["rev_yoy"][t]
        eps_yoy_score = scored_metrics["eps_yoy"][t]
        margin_level_score = scored_metrics["margin_level"][t]
        margin_change_score = scored_metrics["margin_change_yoy"][t]
        margin_trend_score = (margin_level_score + margin_change_score) / 2.0
        quarterly_score = _clamp01(
            (rev_yoy_score + eps_yoy_score + margin_trend_score) / 3.0
        )

        base_momentum = scored_metrics["momentum_raw"][t]
        if d.trend_filter is not None:
            momentum_score = _clamp01(base_momentum * (0.5 + 0.5 * d.trend_filter))
        else:
            momentum_score = _clamp01(base_momentum * 0.5)
            stock_issues.append(
                ValidationIssue(
                    code="EQUITY_TREND_FILTER_MISSING",
                    status=ValidityStatus.MISSING_INPUT,
                    severity=IssueSeverity.LOW,
                    message=f"{t}: MA50 or current_price missing; conservative 0.5 trend factor applied.",
                    field_names=["prices.current_price", "prices.ma50"],
                )
            )

        risk_score = scored_metrics["volatility"][t]

        usp2_val = d.usp2 if d.usp2 is not None else 0.5
        usp3_val = d.usp3 if d.usp3 is not None else 0.5
        usp_score = _clamp01((usp2_val + usp3_val) / 2.0)

        # BaselineHealth absolute floors (§3.6) with 0.5 neutral missing rule (§2.3)
        f_profit = (1.0 if d.roe >= 0.0 else 0.0) if d.roe is not None else 0.5
        f_growth = (1.0 if d.rev_growth >= 0.0 else 0.0) if d.rev_growth is not None else 0.5
        f_margin = (
            (1.0 if d.profit_margin >= 0.0 else 0.0) if d.profit_margin is not None else 0.5
        )
        baseline_health = _clamp01((f_profit + f_growth + f_margin) / 3.0)

        business_quality = _clamp01(0.8 * fundamental_score + 0.2 * usp_score)
        adj_business_quality = _clamp01(baseline_health * business_quality)
        fundamental_composite = _clamp01(0.6 * adj_business_quality + 0.4 * quarterly_score)
        decision_score = _clamp01(
            w_f * fundamental_composite + w_m * momentum_score + w_r * risk_score
        )

        # Optional `wealth_vault_app_modified).pdf` extension scores
        mom_star: Optional[float] = None
        if policy.momentum_horizon_weights is not None:
            hw = policy.momentum_horizon_weights
            mom_star = _clamp01(
                hw.w_1m * scored_metrics["returns_1m"][t]
                + hw.w_3m * scored_metrics["returns_3m"][t]
                + hw.w_6m * scored_metrics["returns_6m"][t]
                + hw.w_12m * scored_metrics["returns_12m"][t]
            )

        risk_adj_components = [
            scored_metrics["sharpe_ratio"][t],
            scored_metrics["sortino_ratio"][t],
            scored_metrics["max_drawdown"][t],
        ]
        risk_adj_present = any(
            not missing_metrics[name][t] for name in ("sharpe_ratio", "sortino_ratio", "max_drawdown")
        )
        risk_adj_score = (
            _clamp01(sum(risk_adj_components) / 3.0) if risk_adj_present else None
        )

        value_present = any(
            not missing_metrics[name][t] for name in ("pe_ratio", "ev_to_ebitda", "fcf_yield")
        )
        value_score = (
            _clamp01(
                (
                    scored_metrics["pe_ratio"][t]
                    + scored_metrics["ev_to_ebitda"][t]
                    + scored_metrics["fcf_yield"][t]
                )
                / 3.0
            )
            if value_present
            else None
        )

        usp_star = _compute_usp_star(stock, policy, usp_score)

        atomic_map: dict[str, float] = {
            "ROEScore": _round6(roe_score),
            "RevGrowthScore": _round6(rev_growth_score),
            "ProfitMarginScore": _round6(margin_score),
            "RnDScore": _round6(rnd_score),
            "RevYoYScore": _round6(rev_yoy_score),
            "EPSYoYScore": _round6(eps_yoy_score),
            "MarginLevelScore": _round6(margin_level_score),
            "MarginChangeScore": _round6(margin_change_score),
            "BaseMomentumScore": _round6(base_momentum),
            "Momentum1M": _round6(scored_metrics["returns_1m"][t]),
            "Momentum3M": _round6(scored_metrics["returns_3m"][t]),
            "Momentum6M": _round6(scored_metrics["returns_6m"][t]),
            "Momentum12M": _round6(scored_metrics["returns_12m"][t]),
            "RiskScore": _round6(risk_score),
            "SharpeScore": _round6(scored_metrics["sharpe_ratio"][t]),
            "SortinoScore": _round6(scored_metrics["sortino_ratio"][t]),
            "MaxDDScore": _round6(scored_metrics["max_drawdown"][t]),
            "PEScore": _round6(scored_metrics["pe_ratio"][t]),
            "EVEBITDAScore": _round6(scored_metrics["ev_to_ebitda"][t]),
            "FCFYieldScore": _round6(scored_metrics["fcf_yield"][t]),
            "USP2": _round6(usp2_val),
            "USP3": _round6(usp3_val),
        }

        optimized_weighted_score: Optional[float] = None
        if empirical_weights:
            present_weight_sum = sum(
                w for fname, w in empirical_weights.items() if fname in atomic_map
            )
            if present_weight_sum > 0.0:
                weighted_sum = sum(
                    w * atomic_map[fname]
                    for fname, w in empirical_weights.items()
                    if fname in atomic_map
                )
                optimized_weighted_score = _clamp01(weighted_sum / present_weight_sum)

        final_score_regime: Optional[float] = None
        if regime is not None and regime in policy.regime_group_weights:
            rw = policy.regime_group_weights[regime]
            f_grp = fundamental_score
            m_grp = mom_star if mom_star is not None else momentum_score
            r_grp = risk_adj_score if risk_adj_score is not None else risk_score
            v_grp = value_score if value_score is not None else 0.5
            u_grp = usp_star if usp_star is not None else usp_score
            final_score_regime = _clamp01(
                rw.w_fundamental * f_grp
                + rw.w_momentum * m_grp
                + rw.w_risk * r_grp
                + rw.w_value * v_grp
                + rw.w_usp * u_grp
            )

        raw_action = map_equity_action(decision_score)
        final_action = raw_action
        churn_applied = False
        if stock.previous_state is not None:
            prev = stock.previous_state
            elapsed_days = (as_of - prev.previous_date).days
            score_delta = abs(decision_score - prev.previous_decision_score)
            if not (score_delta > policy.churn_score_delta or elapsed_days >= policy.churn_min_days):
                final_action = prev.previous_recommendation
                churn_applied = True

        valid_core = sum(1 for name in core_required_fields if not missing_metrics[name][t])
        coverage_pct = _round6((valid_core / len(core_required_fields)) * 100.0)
        if valid_core == len(core_required_fields) and not stock_issues:
            validity = ValidityStatus.VALID
        elif valid_core == 0:
            validity = ValidityStatus.MISSING_INPUT
        else:
            validity = ValidityStatus.LOW_CONFIDENCE

        if valid_core < len(core_required_fields):
            missing_names = [
                name for name in core_required_fields if missing_metrics[name][t]
            ]
            stock_issues.append(
                ValidationIssue(
                    code="EQUITY_MISSING_INPUT_NEUTRAL_FALLBACK",
                    status=ValidityStatus.MISSING_INPUT,
                    severity=IssueSeverity.LOW,
                    message=(
                        f"{t}: missing core metrics {missing_names} treated as 0.5 "
                        "neutral before composite averaging."
                    ),
                    field_names=missing_names,
                )
            )

        results.append(
            EquityStockScoreResult(
                ticker=t,
                sector=stock.sector,
                as_of_date=as_of,
                peer_scope_used=peer_scope_by_ticker[t],
                peer_group_size=len(peer_tickers_by_ticker[t]),
                decision_score=_round6(decision_score),
                raw_recommendation=raw_action,
                recommendation=final_action,
                churn_override_applied=churn_applied,
                validity_status=validity,
                data_coverage_pct=coverage_pct,
                factor_breakdown=EquityFactorBreakdown(
                    fundamental_composite=_round6(fundamental_composite),
                    momentum_score=_round6(momentum_score),
                    risk_score=_round6(risk_score),
                    business_quality_score=_round6(business_quality),
                    adj_business_quality=_round6(adj_business_quality),
                    quarterly_score=_round6(quarterly_score),
                    fundamental_score=_round6(fundamental_score),
                    usp_score=_round6(usp_score),
                    baseline_health=_round6(baseline_health),
                    momentum_score_star=_round6(mom_star) if mom_star is not None else None,
                    risk_adj_return_score=_round6(risk_adj_score)
                    if risk_adj_score is not None
                    else None,
                    value_score=_round6(value_score) if value_score is not None else None,
                    usp_score_star=_round6(usp_star) if usp_star is not None else None,
                    optimized_weighted_score=_round6(optimized_weighted_score)
                    if optimized_weighted_score is not None
                    else None,
                    final_score_regime=_round6(final_score_regime)
                    if final_score_regime is not None
                    else None,
                ),
                macro_weights=EquityMacroWeightsOutput(
                    w_fundamental=w_f,
                    w_momentum=w_m,
                    w_risk=w_r,
                    macro_hv=request.macro_flags.macro_hv,
                    macro_ro=request.macro_flags.macro_ro,
                ),
                derived_fields=d,
                atomic_scores=atomic_map,
                issues=stock_issues,
            )
        )

    return EquityScoringResponse(
        as_of_date=as_of,
        regime_classified=regime,
        regime_realized_volatility=reg_vol,
        regime_ma_short=reg_ma_short,
        regime_ma_long=reg_ma_long,
        regime_index_max_drawdown=reg_mdd,
        empirical_factor_weights=empirical_weights,
        factor_efficacy_report=efficacy_report,
        results=results,
        universe_issues=universe_issues,
    )
