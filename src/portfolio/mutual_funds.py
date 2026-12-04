"""12-Layer Mutual Fund Quantitative Decision Engine (`mutual_funds _engine_1.pdf`)."""

from __future__ import annotations

import math
from typing import Optional

from src.financial.enums import ValidityStatus
from src.portfolio.mf_schemas import (
    FundDecisionResult,
    FundHorizonBucket,
    FundRecommendationAction,
    FundRiskBucket,
    FundRole,
    InvestorDecisionProfile,
    MutualFundEvaluationRequest,
    MutualFundEvaluationResponse,
    MutualFundInput,
    MutualFundLayerBreakdown,
)
from src.risk import (
    RiskValidationError,
    compute_average_recovery_days,
    compute_historical_var_cvar,
    compute_max_drawdown,
    compute_sharpe_ratio,
    compute_sortino_ratio,
    compute_volatility_clustering,
    evaluate_crash_windows,
)

_CORE_CATEGORIES = {"Large Cap", "Flexi Cap", "Large & Mid", "Aggressive Hybrid"}
_SMALL_MID_KEYWORDS = ("small", "mid")
_HYBRID_KEYWORDS = ("hybrid", "balanced")


def _clamp01(value: float) -> float:
    return 0.0 if value == 0.0 else float(min(1.0, max(0.0, value)))


def _ols_alpha(xs: list[float], ys: list[float]) -> Optional[float]:
    """Return daily OLS intercept `alpha` in `ys = alpha + beta * xs + eps`."""
    n = len(xs)
    if n < 2 or n != len(ys):
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    var_x = sum((x - mx) ** 2 for x in xs)
    if var_x == 0.0:
        return None
    cov_xy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    beta = cov_xy / var_x
    return my - beta * mx


def _linear_slope(values: list[float]) -> Optional[float]:
    n = len(values)
    if n < 2:
        return None
    mx = (n - 1) / 2.0
    my = sum(values) / n
    denom = sum((i - mx) ** 2 for i in range(n))
    if denom == 0.0:
        return None
    num = sum((i - mx) * (v - my) for i, v in enumerate(values))
    return num / denom


def _rank_percentile_scores(
    values: list[Optional[float]],
    *,
    higher_is_better: bool = True,
) -> list[tuple[float, bool]]:
    """Compute Section 4.1-4.2 peer-set scores `(Rank - 1) / (N - 1)` with tie averaging.

    Returns `(score_in_0_1, was_imputed)` pairs. Missing entries receive neutral `0.5`
    with `was_imputed=True` (§4.2).
    """
    present = [(idx, float(v) if higher_is_better else -float(v)) for idx, v in enumerate(values) if v is not None]
    out: list[tuple[float, bool]] = [(0.5, True) for _ in values]
    m = len(present)
    if m == 0:
        return out
    if m == 1:
        out[present[0][0]] = (0.5, False)
        return out

    sorted_items = sorted(present, key=lambda pair: pair[1])
    if sorted_items[0][1] == sorted_items[-1][1]:
        for idx, _ in present:
            out[idx] = (0.5, False)
        return out

    ranks: dict[int, float] = {}
    i = 0
    while i < m:
        j = i
        while j + 1 < m and sorted_items[j + 1][1] == sorted_items[i][1]:
            j += 1
        avg_rank = ((i + 1) + (j + 1)) / 2.0
        for k in range(i, j + 1):
            ranks[sorted_items[k][0]] = avg_rank
        i = j + 1

    for idx, rank in ranks.items():
        out[idx] = (_clamp01((rank - 1.0) / (m - 1.0)), False)
    return out


def _derive_fund_primitives(
    fund: MutualFundInput,
    *,
    crash_windows: Optional[list[tuple[int, int]]],
    crash_weights: Optional[list[float]],
    expense_eps: float,
) -> dict[str, Optional[float]]:
    """Extract raw primitive metrics from caller time series or scalar overrides."""
    p = fund.primitives
    rets = fund.daily_returns
    b_rets = fund.benchmark_daily_returns
    rf_rets = fund.risk_free_daily_returns

    # 3Y window (trailing 756 observations if longer)
    r_3y = rets[-756:] if rets is not None else None
    b_3y = b_rets[-756:] if b_rets is not None else None
    rf_3y = rf_rets[-756:] if rf_rets is not None else None

    sharpe_3y = p.sharpe_3y
    if sharpe_3y is None and r_3y is not None and len(r_3y) >= 2:
        try:
            sharpe_3y = compute_sharpe_ratio(r_3y, rf_3y)
        except RiskValidationError:
            pass

    sortino_3y = p.sortino_3y
    if sortino_3y is None and r_3y is not None and len(r_3y) >= 2:
        try:
            sortino_3y = compute_sortino_ratio(r_3y, rf_3y)
        except RiskValidationError:
            pass

    max_dd_3y = p.max_drawdown_3y_signed
    synthetic_nav: Optional[list[float]] = None
    if r_3y is not None and len(r_3y) >= 1:
        nav = [1.0]
        for r in r_3y:
            nav.append(max(1e-12, nav[-1] * (1.0 + r)))
        synthetic_nav = nav
        if max_dd_3y is None:
            try:
                max_dd_3y = -compute_max_drawdown(synthetic_nav)
            except RiskValidationError:
                pass

    hit_ratio_3y = p.hit_ratio_3y
    alpha_mean = p.alpha_mean
    alpha_vol = p.alpha_vol
    alpha_hit = p.alpha_hit
    ir_mean = p.ir_mean
    upside_capture = p.upside_capture
    downside_capture = p.downside_capture
    alpha_trend = p.alpha_trend
    fwd_alpha_trend = p.forward_alpha_trend

    if r_3y is not None and b_3y is not None and len(r_3y) >= 21:
        # Capture ratios (§6.4)
        up_pairs = [(r, b) for r, b in zip(r_3y, b_3y) if b > 0.0]
        down_pairs = [(r, b) for r, b in zip(r_3y, b_3y) if b < 0.0]
        if upside_capture is None and up_pairs:
            denom = sum(b for _, b in up_pairs)
            if denom != 0.0:
                upside_capture = sum(r for r, _ in up_pairs) / denom
        if downside_capture is None and down_pairs:
            denom = sum(b for _, b in down_pairs)
            if denom != 0.0:
                downside_capture = sum(r for r, _ in down_pairs) / denom

        # Rolling 252-day windows stepped by 21 trading days (§6.2)
        if len(r_3y) >= 252:
            win_alphas: list[float] = []
            win_irs: list[float] = []
            win_hit_excess: list[float] = []
            for start in range(0, len(r_3y) - 252 + 1, 21):
                rw = r_3y[start : start + 252]
                bw = b_3y[start : start + 252]
                rfw = rf_3y[start : start + 252] if rf_3y is not None else None
                fund_cum = math.prod(1.0 + v for v in rw) - 1.0
                bench_cum = math.prod(1.0 + v for v in bw) - 1.0
                win_hit_excess.append(fund_cum - bench_cum)

                alpha_daily = _ols_alpha(bw, rw)
                if alpha_daily is not None:
                    win_alphas.append(252.0 * alpha_daily)
                    mb = sum(bw) / len(bw)
                    mr = sum(rw) / len(rw)
                    var_b = sum((v - mb) ** 2 for v in bw)
                    beta = sum((b_i - mb) * (r_i - mr) for b_i, r_i in zip(bw, rw)) / var_b
                    resid = [r_i - (alpha_daily + beta * b_i) for r_i, b_i in zip(rw, bw)]
                    res_sd = math.sqrt(sum((e - sum(resid) / len(resid)) ** 2 for e in resid) / (len(resid) - 1))
                    if res_sd > 0.0:
                        win_irs.append((alpha_daily / res_sd) * math.sqrt(252.0))
                _ = rfw

            if hit_ratio_3y is None and win_hit_excess:
                hit_ratio_3y = sum(1 for x in win_hit_excess if x > 0.0) / len(win_hit_excess)
            if win_alphas:
                if alpha_mean is None:
                    alpha_mean = sum(win_alphas) / len(win_alphas)
                if alpha_vol is None and len(win_alphas) >= 2:
                    m_a = sum(win_alphas) / len(win_alphas)
                    alpha_vol = math.sqrt(sum((a - m_a) ** 2 for a in win_alphas) / (len(win_alphas) - 1))
                if alpha_hit is None:
                    alpha_hit = sum(1 for a in win_alphas if a > 0.0) / len(win_alphas)
                if alpha_trend is None and len(win_alphas) >= 2:
                    alpha_trend = _linear_slope(win_alphas)
                if fwd_alpha_trend is None and len(win_alphas) >= 2:
                    fwd_alpha_trend = _linear_slope(win_alphas[-12:])
            if ir_mean is None and win_irs:
                ir_mean = sum(win_irs) / len(win_irs)

    # Flows (§7.4)
    avg_flow_6m = p.avg_flow_6m
    if (
        avg_flow_6m is None
        and fund.monthly_aum is not None
        and fund.monthly_returns is not None
        and len(fund.monthly_aum) >= 2
        and len(fund.monthly_aum) == len(fund.monthly_returns)
    ):
        flow_rates: list[float] = []
        for idx in range(1, len(fund.monthly_aum)):
            prev_aum = fund.monthly_aum[idx - 1]
            curr_aum = fund.monthly_aum[idx]
            ret_m = fund.monthly_returns[idx]
            flow_rates.append((curr_aum - prev_aum * (1.0 + ret_m)) / prev_aum)
        if flow_rates:
            recent_flows = flow_rates[-6:]
            avg_flow_6m = sum(recent_flows) / len(recent_flows)

    # 1Y / 3Y returns
    ret_1y = p.ret_1y
    if ret_1y is None and rets is not None and len(rets) >= 252:
        ret_1y = math.prod(1.0 + r for r in rets[-252:]) - 1.0
    ret_3y = p.ret_3y
    if ret_3y is None and r_3y is not None and len(r_3y) >= 252:
        ret_3y = math.prod(1.0 + r for r in r_3y) - 1.0
    bench_ret_3y = p.benchmark_ret_3y
    if bench_ret_3y is None and b_3y is not None and len(b_3y) >= 252:
        bench_ret_3y = math.prod(1.0 + b for b in b_3y) - 1.0

    # Active share (§9.1) & Sector drift (§9.3)
    active_share = p.active_share
    if active_share is None and fund.holding_weights is not None and fund.benchmark_holding_weights is not None:
        keys = set(fund.holding_weights.keys()) | set(fund.benchmark_holding_weights.keys())
        active_share = 0.5 * sum(
            abs(fund.holding_weights.get(k, 0.0) - fund.benchmark_holding_weights.get(k, 0.0))
            for k in keys
        )

    sector_drift = p.sector_drift
    if sector_drift is None and fund.sector_weights_quarterly is not None and len(fund.sector_weights_quarterly) >= 2:
        deltas: list[float] = []
        for q_prev, q_curr in zip(fund.sector_weights_quarterly[:-1], fund.sector_weights_quarterly[1:]):
            all_secs = set(q_prev.keys()) | set(q_curr.keys())
            if all_secs:
                deltas.append(
                    sum(abs(q_curr.get(s, 0.0) - q_prev.get(s, 0.0)) for s in all_secs) / len(all_secs)
                )
        if deltas:
            sector_drift = sum(deltas) / len(deltas)

    # Layer 7 Risk & Stress (§11 via src.risk)
    cvar_ret = p.cvar_95_return
    if cvar_ret is None and r_3y is not None and len(r_3y) >= 20:
        try:
            cvar_ret = compute_historical_var_cvar(r_3y, confidence_level=0.95).cvar_return
        except RiskValidationError:
            pass

    crash_excess = p.crash_excess
    if (
        crash_excess is None
        and r_3y is not None
        and b_3y is not None
        and crash_windows is not None
        and crash_windows
    ):
        try:
            crash_excess, _ = evaluate_crash_windows(
                r_3y, b_3y, crash_windows, window_weights=crash_weights
            )
        except RiskValidationError:
            pass

    recovery_avg = p.recovery_avg_days
    if recovery_avg is None and synthetic_nav is not None and len(synthetic_nav) >= 2:
        try:
            recovery_avg = compute_average_recovery_days(synthetic_nav)
        except RiskValidationError:
            pass

    vol_cluster = p.vol_cluster
    if vol_cluster is None and r_3y is not None and len(r_3y) >= 10:
        try:
            vol_cluster = compute_volatility_clustering(r_3y)
        except RiskValidationError:
            pass

    # Derived Layer 6 ActiveWithAlpha & Layer 9 Cost primitives
    active_with_alpha = (
        active_share * max(0.0, alpha_mean)
        if active_share is not None and alpha_mean is not None
        else None
    )
    alpha_per_cost = (
        alpha_mean / (fund.expense_ratio + expense_eps)
        if alpha_mean is not None and fund.expense_ratio is not None
        else None
    )
    net_excess_3y = (
        (ret_3y - bench_ret_3y) - fund.expense_ratio
        if ret_3y is not None and bench_ret_3y is not None and fund.expense_ratio is not None
        else None
    )

    return {
        "sharpe_3y": sharpe_3y,
        "sortino_3y": sortino_3y,
        "max_drawdown_3y_signed": max_dd_3y,
        "hit_ratio_3y": hit_ratio_3y,
        "alpha_mean": alpha_mean,
        "alpha_vol": alpha_vol,
        "alpha_hit": alpha_hit,
        "ir_mean": ir_mean,
        "upside_capture": upside_capture,
        "downside_capture": downside_capture,
        "alpha_trend": alpha_trend,
        "fwd_alpha_trend": fwd_alpha_trend,
        "hit_change": p.hit_change,
        "avg_flow_6m": avg_flow_6m,
        "ret_1y": ret_1y,
        "regime_excess_ret": p.regime_excess_ret,
        "regime_sharpe": p.regime_sharpe,
        "active_share": active_share,
        "style_var_size": p.style_var_size,
        "style_var_value": p.style_var_value,
        "sector_drift": sector_drift,
        "turnover_avg": p.turnover_avg,
        "non_consensus_pos": p.non_consensus_pos,
        "strategy_dev": p.strategy_dev,
        "active_with_alpha": active_with_alpha,
        "cvar_95_return": cvar_ret,
        "crash_excess": crash_excess,
        "recovery_avg_days": recovery_avg,
        "vol_cluster": vol_cluster,
        "time_trend_composite": p.time_trend_composite,
        "time_variance_composite": p.time_variance_composite,
        "alpha_per_cost": alpha_per_cost,
        "net_excess_3y": net_excess_3y,
    }


def _map_mf_action(score: float) -> FundRecommendationAction:
    if score > 0.75:
        return FundRecommendationAction.STRONG_BUY
    if score > 0.60:
        return FundRecommendationAction.BUY
    if score > 0.40:
        return FundRecommendationAction.HOLD
    if score > 0.25:
        return FundRecommendationAction.TRIM
    return FundRecommendationAction.SELL


def _horizon_bucket(category: str, risk_bucket: FundRiskBucket) -> FundHorizonBucket:
    low_cat = category.lower()
    if any(k in low_cat for k in _SMALL_MID_KEYWORDS):
        return FundHorizonBucket.VERY_LONG
    if any(k in low_cat for k in _HYBRID_KEYWORDS):
        return FundHorizonBucket.LONG if risk_bucket == FundRiskBucket.AGGRESSIVE else FundHorizonBucket.MEDIUM
    return FundHorizonBucket.LONG


def evaluate_mutual_funds(request: MutualFundEvaluationRequest) -> MutualFundEvaluationResponse:
    """Run peer-normalized 12-Layer Mutual Fund evaluation and Investor Decision mapping."""
    cfg = request.config
    funds = request.funds
    n_funds = len(funds)

    cat_counts: dict[str, int] = {}
    for f in funds:
        cat_counts[f.category] = cat_counts.get(f.category, 0) + 1

    raw_list = [
        _derive_fund_primitives(
            f,
            crash_windows=request.crash_windows,
            crash_weights=request.crash_window_weights,
            expense_eps=cfg.expense_epsilon,
        )
        for f in funds
    ]

    # Category-relative 1Y momentum (§7.5)
    ret_1y_vals = [r["ret_1y"] for r in raw_list if r["ret_1y"] is not None]
    cat_avg_ret_1y = sum(ret_1y_vals) / len(ret_1y_vals) if ret_1y_vals else None
    for r in raw_list:
        r["cat_rel_ret_1y"] = (
            r["ret_1y"] - cat_avg_ret_1y
            if r["ret_1y"] is not None and cat_avg_ret_1y is not None
            else None
        )

    # Non-consensus positioning across category holding weights if not pre-supplied (§10.1)
    if any(f.holding_weights is not None for f in funds):
        all_h_keys: set[str] = set()
        h_funds = [f for f in funds if f.holding_weights is not None]
        for f in h_funds:
            assert f.holding_weights is not None
            all_h_keys |= set(f.holding_weights.keys())
        cat_weights = {
            hk: sum((f.holding_weights or {}).get(hk, 0.0) for f in h_funds) / len(h_funds)
            for hk in all_h_keys
        }
        for idx, f in enumerate(funds):
            if raw_list[idx]["non_consensus_pos"] is None and f.holding_weights is not None:
                raw_list[idx]["non_consensus_pos"] = 0.5 * sum(
                    abs(f.holding_weights.get(hk, 0.0) - cat_weights[hk]) for hk in all_h_keys
                )

    # Score every primitive across the peer set (§4.1-4.2)
    higher_specs = {
        "sharpe_3y": True,
        "sortino_3y": True,
        "max_drawdown_3y_signed": True,  # -0.05 > -0.30 -> higher signed is better
        "hit_ratio_3y": True,
        "alpha_mean": True,
        "alpha_vol": False,
        "alpha_hit": True,
        "ir_mean": True,
        "upside_capture": True,
        "downside_capture": False,
        "fwd_alpha_trend": True,
        "hit_change": True,
        "avg_flow_6m": True,
        "cat_rel_ret_1y": True,
        "regime_excess_ret": True,
        "regime_sharpe": True,
        "active_share": True,
        "style_var_size": False,
        "style_var_value": False,
        "sector_drift": False,
        "turnover_avg": False,
        "non_consensus_pos": True,
        "strategy_dev": True,
        "active_with_alpha": True,
        "cvar_95_return": True,          # -0.02 > -0.10 -> higher cvar return is better
        "crash_excess": True,
        "recovery_avg_days": False,
        "vol_cluster": False,
        "time_trend_composite": True,
        "time_variance_composite": False,
        "alpha_per_cost": True,
        "net_excess_3y": True,
    }

    scored: dict[str, list[tuple[float, bool]]] = {
        key: _rank_percentile_scores(
            [raw_list[idx].get(key) for idx in range(n_funds)],
            higher_is_better=is_higher,
        )
        for key, is_higher in higher_specs.items()
    }

    prelim_results: list[tuple[FundDecisionResult, float]] = []
    tracked_keys = list(higher_specs.keys())

    for idx, fund in enumerate(funds):
        raw = raw_list[idx]
        s = {k: scored[k][idx][0] for k in tracked_keys}
        imputed_flags = [scored[k][idx][1] for k in tracked_keys]
        coverage = sum(1 for imp in imputed_flags if not imp) / len(tracked_keys)

        # Layer 1 — Fundamental Quality (§5)
        rap = 0.35 * s["sharpe_3y"] + 0.35 * s["sortino_3y"] + 0.30 * s["hit_ratio_3y"]
        q_score = _clamp01(0.75 * rap + 0.25 * s["max_drawdown_3y_signed"])

        # Layer 2 — Manager Skill (§6)
        trend_val = raw.get("alpha_trend")
        decay_flag = bool(
            trend_val is not None
            and trend_val < 0.0
            and abs(trend_val) > cfg.alpha_decay_trend_threshold
        )
        decay_penalty = 0.20 if decay_flag else 0.0
        skill_raw = (
            0.25 * s["alpha_mean"]
            + 0.15 * s["alpha_vol"]
            + 0.15 * s["alpha_hit"]
            + 0.15 * s["ir_mean"]
            + 0.15 * s["upside_capture"]
            + 0.15 * s["downside_capture"]
        )
        s_score = _clamp01(max(0.0, skill_raw - decay_penalty))

        # Layer 3 — Forward Signal (§7)
        f_score = _clamp01(
            0.35 * s["fwd_alpha_trend"]
            + 0.25 * s["hit_change"]
            + 0.20 * s["avg_flow_6m"]
            + 0.20 * s["cat_rel_ret_1y"]
        )

        # Layer 4 — Regime Robustness (§8)
        rreg_score = _clamp01(0.6 * s["regime_excess_ret"] + 0.4 * s["regime_sharpe"])

        # Layer 5 — Portfolio Intelligence (§9)
        style_cons = 0.5 * s["style_var_size"] + 0.5 * s["style_var_value"]
        pint_score = _clamp01(
            0.35 * s["active_share"]
            + 0.25 * style_cons
            + 0.25 * s["sector_drift"]
            + 0.15 * s["turnover_avg"]
        )

        # Layer 6 — Edge / Differentiation (§10)
        e_score = _clamp01(
            0.40 * s["active_with_alpha"]
            + 0.30 * s["non_consensus_pos"]
            + 0.30 * s["strategy_dev"]
        )

        # Layer 7 — Risk & Stress (§11)
        risk_score = _clamp01(
            0.35 * s["cvar_95_return"]
            + 0.25 * s["crash_excess"]
            + 0.25 * s["recovery_avg_days"]
            + 0.15 * s["vol_cluster"]
        )

        # Layer 8 — Time Structure (§12)
        ts_score = _clamp01(0.6 * s["time_trend_composite"] + 0.4 * s["time_variance_composite"])

        # Layer 9 — Cost Efficiency (§13)
        cost_score = _clamp01(0.6 * s["alpha_per_cost"] + 0.4 * s["net_excess_3y"])

        # Layer 10 — Investor Decision (§14)
        core_likelihood = _clamp01(0.4 * q_score + 0.2 * s_score + 0.2 * rreg_score + 0.2 * risk_score)
        role = FundRole.CORE if (core_likelihood >= 0.70 and fund.category in _CORE_CATEGORIES) else FundRole.SATELLITE
        sip_pref = _clamp01(0.5 * risk_score + 0.5 * ts_score)
        sip_suitable = sip_pref >= 0.60
        lump_sum_pref = s["crash_excess"] >= 0.60 and risk_score >= 0.60
        risk_raw = _clamp01(1.0 - risk_score)
        if risk_raw < 0.30:
            r_bucket = FundRiskBucket.CONSERVATIVE
        elif risk_raw < 0.60:
            r_bucket = FundRiskBucket.MODERATE
        else:
            r_bucket = FundRiskBucket.AGGRESSIVE
        h_bucket = _horizon_bucket(fund.category, r_bucket)

        # Layer 12 — Final Decision (§16)
        qs = math.sqrt(q_score * s_score)
        sf = math.sqrt(s_score * f_score)
        edge_risk_pen = (1.0 - risk_score) * e_score if (e_score < 0.40 and risk_score < 0.40) else 0.0
        regime_pen = max(0.0, 0.50 - rreg_score) * (1.0 - pint_score)
        base = (
            0.22 * q_score
            + 0.18 * s_score
            + 0.15 * f_score
            + 0.10 * rreg_score
            + 0.10 * pint_score
            + 0.08 * e_score
            + 0.10 * risk_score
            + 0.07 * cost_score
        )
        bonus = 0.10 * qs + 0.10 * sf
        penalty = 0.15 * edge_risk_pen + 0.10 * regime_pen
        raw_dec = base + bonus - penalty
        dec_score = _clamp01(raw_dec)

        layer_vals = [q_score, s_score, f_score, rreg_score, pint_score, e_score, risk_score, cost_score, ts_score]
        mean_l = sum(layer_vals) / len(layer_vals)
        var_scores = sum((lv - mean_l) ** 2 for lv in layer_vals) / len(layer_vals)

        mapped_rec = _map_mf_action(dec_score)
        churn_controlled = False
        if (
            fund.previous_decision_score is not None
            and fund.previous_recommendation is not None
            and fund.previous_evaluation_date is not None
        ):
            days_elapsed = (request.evaluation_date - fund.previous_evaluation_date).days
            score_delta = abs(dec_score - fund.previous_decision_score)
            if score_delta <= 0.10 and days_elapsed < 30 and mapped_rec != fund.previous_recommendation:
                mapped_rec = fund.previous_recommendation
                churn_controlled = True

        notes: list[str] = []
        used_fallback = cat_counts[fund.category] < cfg.min_peer_category_size
        if used_fallback:
            notes.append(
                f"Category count ({cat_counts[fund.category]}) < {cfg.min_peer_category_size}; "
                "used broad peer set ranking (§2)."
            )
        if coverage < 1.0:
            notes.append(
                f"DataCoverage={coverage:.2f}; missing primitive inputs defaulted to 0.5 inside peer scores (§4.2)."
            )

        status = ValidityStatus.LOW_CONFIDENCE if coverage < 0.5 else ValidityStatus.VALID
        res = FundDecisionResult(
            fund_id=fund.fund_id,
            category=fund.category,
            peer_group_size=n_funds,
            used_broad_peer_fallback=used_fallback,
            data_coverage=coverage,
            confidence=coverage,  # finalized cleanly below after AgreementScore cross-peer ranking
            raw_decision_score=raw_dec,
            decision_score=dec_score,
            recommendation=mapped_rec,
            churn_controlled=churn_controlled,
            validity_status=status,
            layers=MutualFundLayerBreakdown(
                fundamental_quality=q_score,
                manager_skill=s_score,
                forward_outperformance_prob=f_score,
                regime_robustness=rreg_score,
                portfolio_quality=pint_score,
                edge_score=e_score,
                risk_behavior=risk_score,
                time_structure=ts_score,
                cost_efficiency=cost_score,
                skill_decay_flag=decay_flag,
            ),
            investor_profile=InvestorDecisionProfile(
                core_likelihood=core_likelihood,
                role=role,
                sip_preference=sip_pref,
                sip_suitable=sip_suitable,
                lump_sum_preferred=lump_sum_pref,
                risk_score_raw=risk_raw,
                risk_bucket=r_bucket,
                horizon_bucket=h_bucket,
            ),
            raw_primitives=raw,
            notes=notes,
        )
        prelim_results.append((res, var_scores))

    # §16.4 AgreementScore across peer set -> Confidence = 0.7 * AgreementScore + 0.3 * DataCoverage
    agree_scores = _rank_percentile_scores(
        [v for _, v in prelim_results],
        higher_is_better=False,
    )
    final_results: list[FundDecisionResult] = []
    for idx, (res, _) in enumerate(prelim_results):
        agree = agree_scores[idx][0]
        final_conf = _clamp01(0.7 * agree + 0.3 * res.data_coverage)
        final_results.append(res.model_copy(update={"confidence": final_conf}))

    return MutualFundEvaluationResponse(
        evaluation_date=request.evaluation_date,
        fund_count=len(final_results),
        results=final_results,
    )
