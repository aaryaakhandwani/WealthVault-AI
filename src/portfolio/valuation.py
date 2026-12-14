"""Multi-asset portfolio valuation, allocation aggregation, risk & performance integration."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Optional

from src.financial.enums import UnitScale, ValidityStatus
from src.financial.normalization import _INR_CRORE_MULTIPLIERS, normalize_monetary_value
from src.portfolio.construction import build_portfolio_construction, compute_active_share
from src.portfolio.schemas import (
    HoldingPositionInput,
    HoldingValuationOutput,
    PerformanceSummary,
    PortfolioAnalysisResponse,
    PortfolioDataIssue,
    PortfolioSnapshotPoint,
    PortfolioValuationRequest,
)
from src.risk import (
    RiskValidationError,
    compute_annualized_volatility,
    compute_diversification_score,
    compute_historical_var_cvar,
    compute_max_drawdown,
    compute_sharpe_ratio,
)

_VALUATION_DISCREPANCY_TOL = 0.01


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _to_output_unit(
    raw_value: Optional[float],
    *,
    src_scale: UnitScale,
    currency: str,
    fx_rate_to_inr: Optional[float],
    output_scale: UnitScale,
) -> tuple[Optional[float], ValidityStatus]:
    norm_cr, status, _ = normalize_monetary_value(
        raw_value,
        unit_scale=src_scale,
        currency=currency,
        fx_rate_to_inr=fx_rate_to_inr,
    )
    if norm_cr is None:
        return None, status
    target_mult = _INR_CRORE_MULTIPLIERS[output_scale]
    return _clean_zero(norm_cr / target_mult), status


def _value_single_holding(
    h: HoldingPositionInput,
    *,
    valuation_date: date,
    output_scale: UnitScale,
) -> tuple[HoldingValuationOutput, list[PortfolioDataIssue]]:
    issues: list[PortfolioDataIssue] = []
    notes: list[str] = []
    hid = h.holding_id

    if h.as_of_date is not None and h.as_of_date > valuation_date:
        issues.append(
            PortfolioDataIssue(
                code="FUTURE_DATED_HOLDING_SNAPSHOT",
                status=ValidityStatus.PERIOD_MISMATCH,
                message=f"Holding {hid!r} as_of_date ({h.as_of_date}) is after valuation_date ({valuation_date}).",
                holding_ids=[hid],
            )
        )
        return (
            HoldingValuationOutput(
                holding_id=hid,
                asset_type=h.asset_type,
                asset_class=h.asset_class,
                sector=h.sector,
                valuation_status=ValidityStatus.PERIOD_MISMATCH,
                pnl_status=ValidityStatus.PERIOD_MISMATCH,
                notes=[f"Future-dated snapshot {h.as_of_date} > {valuation_date}."],
            ),
            issues,
        )

    # 1. Resolve Market Value
    mv: Optional[float] = None
    val_status = ValidityStatus.VALID

    computed_mv: Optional[float] = None
    computed_mv_status = ValidityStatus.MISSING_INPUT
    if h.quantity is not None and h.current_price is not None:
        raw_mv_rupees = h.quantity * h.current_price
        computed_mv, computed_mv_status = _to_output_unit(
            raw_mv_rupees,
            src_scale=UnitScale.RUPEES,
            currency=h.currency,
            fx_rate_to_inr=h.fx_rate_to_inr,
            output_scale=output_scale,
        )

    explicit_mv: Optional[float] = None
    explicit_mv_status = ValidityStatus.MISSING_INPUT
    if h.market_value is not None:
        explicit_mv, explicit_mv_status = _to_output_unit(
            h.market_value,
            src_scale=h.unit_scale,
            currency=h.currency,
            fx_rate_to_inr=h.fx_rate_to_inr,
            output_scale=output_scale,
        )

    if explicit_mv_status == ValidityStatus.UNIT_MISMATCH or computed_mv_status == ValidityStatus.UNIT_MISMATCH:
        val_status = ValidityStatus.UNIT_MISMATCH
        issues.append(
            PortfolioDataIssue(
                code="MISSING_FX_RATE_FOR_HOLDING",
                status=ValidityStatus.UNIT_MISMATCH,
                message=f"Holding {hid!r} reports currency {h.currency!r} without fx_rate_to_inr.",
                holding_ids=[hid],
            )
        )
    elif explicit_mv is not None and computed_mv is not None:
        mv = explicit_mv
        rupee_floor = 1e-7 / _INR_CRORE_MULTIPLIERS[output_scale]
        rel_diff = abs(explicit_mv - computed_mv) / max(abs(computed_mv), rupee_floor)
        if rel_diff > _VALUATION_DISCREPANCY_TOL:
            val_status = ValidityStatus.OUTLIER_REVIEW
            issues.append(
                PortfolioDataIssue(
                    code="HOLDING_VALUATION_DISCREPANCY",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message=(
                        f"Holding {hid!r} explicit market_value differs from quantity*current_price "
                        f"by {rel_diff * 100:.2f}%."
                    ),
                    holding_ids=[hid],
                )
            )
            notes.append("Used caller-supplied market_value; discrepancy vs quantity*price flagged.")
        elif explicit_mv_status == ValidityStatus.LOW_CONFIDENCE:
            val_status = ValidityStatus.LOW_CONFIDENCE
    elif explicit_mv is not None:
        mv = explicit_mv
        val_status = explicit_mv_status
    elif computed_mv is not None:
        mv = computed_mv
        val_status = computed_mv_status
    else:
        val_status = ValidityStatus.MISSING_INPUT
        issues.append(
            PortfolioDataIssue(
                code="HOLDING_MISSING_PRICE_AND_VALUE",
                status=ValidityStatus.MISSING_INPUT,
                message=f"Holding {hid!r} lacks both market_value and (quantity + current_price).",
                holding_ids=[hid],
            )
        )

    # 2. Resolve Cost Basis Total (never invented if omitted)
    cb: Optional[float] = None
    cb_status = ValidityStatus.MISSING_INPUT
    computed_cb: Optional[float] = None
    computed_cb_status = ValidityStatus.MISSING_INPUT
    if h.quantity is not None and h.cost_basis_price is not None:
        computed_cb, computed_cb_status = _to_output_unit(
            h.quantity * h.cost_basis_price,
            src_scale=UnitScale.RUPEES,
            currency=h.currency,
            fx_rate_to_inr=h.fx_rate_to_inr,
            output_scale=output_scale,
        )

    explicit_cb: Optional[float] = None
    explicit_cb_status = ValidityStatus.MISSING_INPUT
    if h.cost_basis_total is not None:
        explicit_cb, explicit_cb_status = _to_output_unit(
            h.cost_basis_total,
            src_scale=h.unit_scale,
            currency=h.currency,
            fx_rate_to_inr=h.fx_rate_to_inr,
            output_scale=output_scale,
        )

    if explicit_cb_status == ValidityStatus.UNIT_MISMATCH or computed_cb_status == ValidityStatus.UNIT_MISMATCH:
        cb_status = ValidityStatus.UNIT_MISMATCH
    elif explicit_cb is not None and computed_cb is not None:
        cb = explicit_cb
        rupee_floor = 1e-7 / _INR_CRORE_MULTIPLIERS[output_scale]
        cb_rel_diff = abs(explicit_cb - computed_cb) / max(abs(computed_cb), rupee_floor)
        if cb_rel_diff > _VALUATION_DISCREPANCY_TOL:
            cb_status = ValidityStatus.OUTLIER_REVIEW
            issues.append(
                PortfolioDataIssue(
                    code="COST_BASIS_DISCREPANCY",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    message=(
                        f"Holding {hid!r} explicit cost_basis_total differs from quantity*cost_basis_price "
                        f"by {cb_rel_diff * 100:.2f}%."
                    ),
                    holding_ids=[hid],
                )
            )
            notes.append("Used caller-supplied cost_basis_total; discrepancy vs quantity*cost_basis_price flagged.")
        else:
            cb_status = explicit_cb_status
    elif explicit_cb is not None:
        cb = explicit_cb
        cb_status = explicit_cb_status
    elif computed_cb is not None:
        cb = computed_cb
        cb_status = computed_cb_status

    # 3. Unrealized P&L & Return
    unrealized_pnl: Optional[float] = None
    unrealized_ret: Optional[float] = None
    pnl_status = ValidityStatus.MISSING_INPUT
    if val_status == ValidityStatus.UNIT_MISMATCH or cb_status == ValidityStatus.UNIT_MISMATCH:
        pnl_status = ValidityStatus.UNIT_MISMATCH
    elif mv is not None and cb is not None:
        unrealized_pnl = _clean_zero(mv - cb)
        if cb > 0.0:
            unrealized_ret = _clean_zero(((mv - cb) / cb) * 100.0)
            pnl_status = (
                ValidityStatus.OUTLIER_REVIEW
                if ValidityStatus.OUTLIER_REVIEW in (val_status, cb_status)
                else val_status
            )
        else:
            pnl_status = ValidityStatus.NOT_INTERPRETABLE
            notes.append("Cost basis is zero; unrealized return percentage is not interpretable.")

    return (
        HoldingValuationOutput(
            holding_id=hid,
            asset_type=h.asset_type,
            asset_class=h.asset_class,
            sector=h.sector,
            market_value=mv,
            cost_basis_total=cb,
            unrealized_pnl=unrealized_pnl,
            unrealized_return_pct=unrealized_ret,
            weight=None,
            valuation_status=val_status,
            pnl_status=pnl_status,
            notes=notes,
        ),
        issues,
    )


def _evaluate_performance(
    snapshots: Optional[list[PortfolioSnapshotPoint]],
    *,
    valuation_date: date,
    output_scale: UnitScale,
) -> tuple[Optional[PerformanceSummary], list[PortfolioDataIssue]]:
    if snapshots is None:
        return None, []
    issues: list[PortfolioDataIssue] = []

    if len(snapshots) < 2:
        issues.append(
            PortfolioDataIssue(
                code="INSUFFICIENT_SNAPSHOTS_FOR_RETURN",
                status=ValidityStatus.MISSING_INPUT,
                message="At least 2 chronological portfolio snapshots are required for return calculation.",
            )
        )
        return (
            PerformanceSummary(
                snapshot_count=len(snapshots),
                status=ValidityStatus.MISSING_INPUT,
                notes=["Fewer than 2 historical snapshots supplied."],
            ),
            issues,
        )

    dates = [s.snapshot_date for s in snapshots]
    if len(set(dates)) != len(dates):
        issues.append(
            PortfolioDataIssue(
                code="DUPLICATE_SNAPSHOT_DATES",
                status=ValidityStatus.PERIOD_MISMATCH,
                message="historical_snapshots contain duplicate snapshot_date entries.",
            )
        )
        return (
            PerformanceSummary(
                snapshot_count=len(snapshots),
                status=ValidityStatus.PERIOD_MISMATCH,
                notes=["Duplicate snapshot_date values cannot establish a return sequence."],
            ),
            issues,
        )

    ordered = sorted(snapshots, key=lambda s: s.snapshot_date)
    if ordered[-1].snapshot_date > valuation_date:
        issues.append(
            PortfolioDataIssue(
                code="FUTURE_DATED_PORTFOLIO_SNAPSHOT",
                status=ValidityStatus.PERIOD_MISMATCH,
                message=f"Snapshot {ordered[-1].snapshot_date} exceeds valuation_date ({valuation_date}).",
            )
        )
        return (
            PerformanceSummary(
                snapshot_count=len(ordered),
                status=ValidityStatus.PERIOD_MISMATCH,
                notes=["Historical snapshot postdates valuation_date."],
            ),
            issues,
        )

    norm_vals: list[float] = []
    norm_flows: list[float] = []
    used_flows = any(s.net_external_flow is not None and s.net_external_flow != 0.0 for s in ordered[1:])
    if ordered[0].net_external_flow is not None and ordered[0].net_external_flow != 0.0:
        issues.append(
            PortfolioDataIssue(
                code="INITIAL_SNAPSHOT_FLOW_IGNORED",
                status=ValidityStatus.LOW_CONFIDENCE,
                message="net_external_flow on initial snapshot establishes starting capital only and is excluded from subperiod TWR.",
            )
        )

    for pt in ordered:
        v, v_stat = _to_output_unit(
            pt.total_value,
            src_scale=pt.unit_scale,
            currency=pt.currency,
            fx_rate_to_inr=pt.fx_rate_to_inr,
            output_scale=output_scale,
        )
        if v is None or v_stat == ValidityStatus.UNIT_MISMATCH:
            issues.append(
                PortfolioDataIssue(
                    code="SNAPSHOT_UNIT_MISMATCH",
                    status=ValidityStatus.UNIT_MISMATCH,
                    message=f"Snapshot on {pt.snapshot_date} has currency {pt.currency!r} without fx_rate_to_inr.",
                )
            )
            return (
                PerformanceSummary(
                    snapshot_count=len(ordered),
                    status=ValidityStatus.UNIT_MISMATCH,
                    notes=["Snapshot missing FX conversion rate."],
                ),
                issues,
            )
        norm_vals.append(v)

        if pt.net_external_flow is not None:
            f_val, f_stat = _to_output_unit(
                pt.net_external_flow,
                src_scale=pt.unit_scale,
                currency=pt.currency,
                fx_rate_to_inr=pt.fx_rate_to_inr,
                output_scale=output_scale,
            )
            norm_flows.append(f_val or 0.0)
        else:
            norm_flows.append(0.0)

    sub_returns: list[float] = []
    synthetic_wealth = [1.0]
    notes: list[str] = []

    for prev_v, curr_v, curr_flow in zip(norm_vals[:-1], norm_vals[1:], norm_flows[1:]):
        if prev_v <= 0.0:
            issues.append(
                PortfolioDataIssue(
                    code="NON_POSITIVE_SNAPSHOT_VALUE",
                    status=ValidityStatus.INVALID_INPUT,
                    message="Normalized previous snapshot value underflowed or became <= 0.0; return sequence is invalid.",
                )
            )
            return (
                PerformanceSummary(
                    snapshot_count=len(ordered),
                    used_external_flow_adjustment=used_flows,
                    status=ValidityStatus.INVALID_INPUT,
                    notes=["Normalized snapshot value underflowed or became non-positive."],
                ),
                issues,
            )
        r_t = (curr_v - curr_flow - prev_v) / prev_v
        if r_t < -1.0:
            issues.append(
                PortfolioDataIssue(
                    code="INVALID_EXTERNAL_FLOW_RETURN",
                    status=ValidityStatus.INVALID_INPUT,
                    message="Net external flow adjustment implies subperiod return < -100%.",
                )
            )
            return (
                PerformanceSummary(
                    snapshot_count=len(ordered),
                    used_external_flow_adjustment=used_flows,
                    status=ValidityStatus.INVALID_INPUT,
                    notes=["Invalid flow-adjusted return (< -100%)."],
                ),
                issues,
            )
        sub_returns.append(r_t)
        synthetic_wealth.append(max(1e-12, synthetic_wealth[-1] * (1.0 + r_t)))

    total_ret = (synthetic_wealth[-1] - 1.0) * 100.0
    period_days = (ordered[-1].snapshot_date - ordered[0].snapshot_date).days
    avg_gap_days = period_days / max(1, len(ordered) - 1)
    if avg_gap_days <= 2.5:
        periods_per_year = 252
    elif 5.0 <= avg_gap_days <= 9.0:
        periods_per_year = 52
    elif 26.0 <= avg_gap_days <= 35.0:
        periods_per_year = 12
    else:
        periods_per_year = max(1, round(365.2425 / max(1.0, avg_gap_days)))

    if used_flows:
        notes.append("Time-weighted return adjusted assuming end-of-subperiod net_external_flow.")

    ann_vol: Optional[float] = None
    sharpe: Optional[float] = None
    max_dd: Optional[float] = None
    var_loss: Optional[float] = None
    cvar_loss: Optional[float] = None

    if len(sub_returns) >= 2:
        try:
            ann_vol = compute_annualized_volatility(sub_returns, trading_days=periods_per_year)
        except RiskValidationError:
            ann_vol = None
        try:
            sharpe = compute_sharpe_ratio(sub_returns, trading_days=periods_per_year)
        except RiskValidationError:
            sharpe = None
    else:
        notes.append("At least 3 snapshots (2 return periods) needed for volatility and Sharpe ratio.")

    try:
        max_dd = compute_max_drawdown(synthetic_wealth)
    except RiskValidationError:
        max_dd = None

    try:
        tail = compute_historical_var_cvar(sub_returns, confidence_level=0.95)
        var_loss = tail.var_loss
        cvar_loss = tail.cvar_loss
    except RiskValidationError:
        pass

    return (
        PerformanceSummary(
            total_return_pct=_clean_zero(total_ret),
            annualized_volatility=ann_vol,
            max_drawdown=max_dd,
            sharpe_ratio=sharpe,
            var_95_loss=var_loss,
            cvar_95_loss=cvar_loss,
            period_days=period_days,
            snapshot_count=len(ordered),
            annualization_periods_per_year=periods_per_year,
            used_external_flow_adjustment=used_flows,
            status=ValidityStatus.LOW_CONFIDENCE if len(sub_returns) < 2 else ValidityStatus.VALID,
            notes=notes,
        ),
        issues,
    )


def evaluate_portfolio(request: PortfolioValuationRequest) -> PortfolioAnalysisResponse:
    """Evaluate multi-asset holdings, weights, risk diversification, and target construction."""
    issues: list[PortfolioDataIssue] = []
    valued_outputs: list[HoldingValuationOutput] = []

    as_of_dates: set[date] = set()
    for h in request.holdings:
        if h.as_of_date is not None:
            as_of_dates.add(h.as_of_date)
        out, h_issues = _value_single_holding(
            h,
            valuation_date=request.valuation_date,
            output_scale=request.output_unit_scale,
        )
        valued_outputs.append(out)
        issues.extend(h_issues)

    if len(as_of_dates) > 1 or any(d < request.valuation_date for d in as_of_dates):
        issues.append(
            PortfolioDataIssue(
                code="STALE_OR_MIXED_HOLDING_DATES",
                status=ValidityStatus.LOW_CONFIDENCE,
                message="Holdings use mixed as_of_date values or lag valuation_date.",
            )
        )

    valued_items = [item for item in valued_outputs if item.market_value is not None]
    valued_count = len(valued_items)
    total_count = len(valued_outputs)

    total_mv: Optional[float] = None
    if valued_items:
        total_mv = _clean_zero(sum(float(item.market_value) for item in valued_items if item.market_value is not None))

    # Assign weights strictly when every holding is valued and total_mv > 0
    weights_by_id: dict[str, Optional[float]] = {}
    alloc_class: dict[str, float] = defaultdict(float)
    alloc_type: dict[str, float] = defaultdict(float)
    alloc_sector: dict[str, float] = defaultdict(float)

    if total_mv is not None and total_mv > 0.0 and valued_count == total_count:
        for item in valued_outputs:
            assert item.market_value is not None
            w = _clean_zero(item.market_value / total_mv)
            item.weight = w
            weights_by_id[item.holding_id] = w
            alloc_class[item.asset_class.value] += w
            alloc_type[item.asset_type.value] += w
            alloc_sector[item.sector or "UNCLASSIFIED"] += w
    else:
        for item in valued_outputs:
            weights_by_id[item.holding_id] = None
        if valued_count == total_count and total_mv == 0.0:
            issues.append(
                PortfolioDataIssue(
                    code="ZERO_TOTAL_PORTFOLIO_VALUE",
                    status=ValidityStatus.NOT_INTERPRETABLE,
                    message="Total portfolio market value is 0.0; weights and allocations are not interpretable.",
                )
            )
        elif valued_count < total_count:
            issues.append(
                PortfolioDataIssue(
                    code="INCOMPLETE_PORTFOLIO_WEIGHTS",
                    status=ValidityStatus.LOW_CONFIDENCE if valued_count > 0 else ValidityStatus.MISSING_INPUT,
                    message=(
                        f"Only {valued_count}/{total_count} holdings have valid market values; "
                        "allocation weights omitted to prevent silent distortion."
                    ),
                    holding_ids=[i.holding_id for i in valued_outputs if i.market_value is None],
                )
            )

    # Matched-subset P&L calculation (never mix partial MV with partial cost basis)
    matched_pnl_items = [
        item for item in valued_outputs if item.market_value is not None and item.cost_basis_total is not None
    ]
    total_cb: Optional[float] = None
    total_pnl: Optional[float] = None
    total_ret: Optional[float] = None
    if matched_pnl_items:
        matched_mv = sum(float(i.market_value) for i in matched_pnl_items if i.market_value is not None)
        total_cb = _clean_zero(sum(float(i.cost_basis_total) for i in matched_pnl_items if i.cost_basis_total is not None))
        total_pnl = _clean_zero(matched_mv - total_cb)
        if total_cb > 0.0:
            total_ret = _clean_zero(((matched_mv - total_cb) / total_cb) * 100.0)
        if len(matched_pnl_items) < total_count:
            issues.append(
                PortfolioDataIssue(
                    code="PARTIAL_COST_BASIS_COVERAGE",
                    status=ValidityStatus.LOW_CONFIDENCE,
                    message=(
                        f"Unrealized P&L computed on {len(matched_pnl_items)}/{total_count} "
                        "holdings with both market value and cost basis."
                    ),
                    holding_ids=[
                        i.holding_id
                        for i in valued_outputs
                        if i.market_value is None or i.cost_basis_total is None
                    ],
                )
            )

    # Portfolio Diversification Integration with `src.risk`
    div_score: Optional[float] = None
    div_status = ValidityStatus.MISSING_INPUT
    if request.correlation_matrix is not None:
        if any(w is None for w in weights_by_id.values()):
            div_status = ValidityStatus.MISSING_INPUT
        else:
            ordered_ids = request.correlation_assets or [h.holding_id for h in request.holdings]
            if set(ordered_ids) != set(weights_by_id.keys()) or len(ordered_ids) != len(weights_by_id):
                div_status = ValidityStatus.INVALID_INPUT
                issues.append(
                    PortfolioDataIssue(
                        code="CORRELATION_ASSET_ID_MISMATCH",
                        status=ValidityStatus.INVALID_INPUT,
                        message="correlation_assets must match portfolio holding_id set one-to-one.",
                    )
                )
            else:
                try:
                    ordered_weights = [float(weights_by_id[hid] or 0.0) for hid in ordered_ids]
                    div_score = compute_diversification_score(
                        ordered_weights,
                        request.correlation_matrix,
                    )
                    div_status = ValidityStatus.VALID
                except RiskValidationError as exc:
                    div_status = ValidityStatus.INVALID_INPUT
                    issues.append(
                        PortfolioDataIssue(
                            code="INVALID_CORRELATION_MATRIX",
                            status=ValidityStatus.INVALID_INPUT,
                            message=str(exc),
                        )
                    )

    active_share, active_status, active_issues = compute_active_share(
        weights_by_id,
        request.holdings,
        request.benchmark_weights,
    )
    issues.extend(active_issues)

    performance, perf_issues = _evaluate_performance(
        request.historical_snapshots,
        valuation_date=request.valuation_date,
        output_scale=request.output_unit_scale,
    )
    issues.extend(perf_issues)

    construction = None
    if request.construction_config is not None:
        construction, const_issues = build_portfolio_construction(
            request.holdings,
            weights_by_id,
            request.construction_config,
            gross_return=request.gross_expected_or_realized_return,
        )
        issues.extend(const_issues)

    # Determine overall_status without masking issues
    statuses = {issue.status for issue in issues}
    if valued_count == 0 and total_mv is None:
        overall_status = (
            ValidityStatus.UNIT_MISMATCH
            if ValidityStatus.UNIT_MISMATCH in statuses
            else ValidityStatus.MISSING_INPUT
        )
    elif ValidityStatus.INVALID_INPUT in statuses or ValidityStatus.UNIT_MISMATCH in statuses or ValidityStatus.PERIOD_MISMATCH in statuses or ValidityStatus.OUTLIER_REVIEW in statuses:
        overall_status = ValidityStatus.OUTLIER_REVIEW
    elif ValidityStatus.LOW_CONFIDENCE in statuses or ValidityStatus.MISSING_INPUT in statuses:
        overall_status = ValidityStatus.LOW_CONFIDENCE
    else:
        overall_status = ValidityStatus.VALID

    return PortfolioAnalysisResponse(
        portfolio_id=request.portfolio_id,
        valuation_date=request.valuation_date,
        currency="INR",
        unit_scale=request.output_unit_scale,
        overall_status=overall_status,
        total_market_value=total_mv,
        total_cost_basis=total_cb,
        total_unrealized_pnl=total_pnl,
        total_unrealized_return_pct=total_ret,
        valued_holding_count=valued_count,
        total_holding_count=total_count,
        holdings=valued_outputs,
        allocation_by_asset_class={k: _clean_zero(v) for k, v in alloc_class.items()},
        allocation_by_asset_type={k: _clean_zero(v) for k, v in alloc_type.items()},
        allocation_by_sector={k: _clean_zero(v) for k, v in alloc_sector.items()},
        diversification_score=div_score,
        diversification_status=div_status,
        active_share=active_share,
        active_share_status=active_status,
        performance=performance,
        construction=construction,
        issues=issues,
    )
