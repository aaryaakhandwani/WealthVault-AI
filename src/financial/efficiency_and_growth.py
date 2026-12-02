"""ROIC, operating efficiency, working-capital cycle, growth, and warning rules."""

from __future__ import annotations

import math
from typing import Optional

from src.financial.enums import IssueSeverity, PeriodType, ValidityStatus
from src.financial.normalization import NormalizedFinancialContext
from src.financial.ratios import (
    _compute_average_denominator,
    _divide_metric,
    _metric,
    _resolve_operating_revenue,
)
from src.financial.schemas import (
    BalanceSheetInputs,
    FinancialMetricOutput,
    IncomeStatementInputs,
    RevenueConsistencySummary,
    ValidationIssue,
)


def compute_roic_metrics(
    ctx: NormalizedFinancialContext,
    *,
    curr_selected_debt: Optional[float],
    curr_unrestricted_cash: Optional[float],
    prev_selected_debt: Optional[float],
    prev_unrestricted_cash: Optional[float],
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue]]:
    """Compute effective tax rate, NOPAT, and ROIC (Section 03.8)."""
    metrics: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []
    policy = ctx.request.policy
    inc = ctx.income

    obs_tax_rate: Optional[float] = None
    selected_tax_rate: Optional[float] = None
    tax_status = ValidityStatus.VALID
    tax_note: Optional[str] = None

    if inc.profit_before_tax is not None and inc.income_tax_expense is not None:
        if inc.profit_before_tax > 0.0:
            obs_tax_rate = inc.income_tax_expense / inc.profit_before_tax
            if policy.plausible_tax_rate_min <= obs_tax_rate <= policy.plausible_tax_rate_max:
                selected_tax_rate = obs_tax_rate
                metrics["effective_tax_rate"] = _metric(
                    "effective_tax_rate",
                    obs_tax_rate,
                    "RATIO",
                    ValidityStatus.VALID,
                    refs=["income_statement.income_tax_expense", "income_statement.profit_before_tax"],
                )
            elif policy.normalized_tax_rate is not None:
                selected_tax_rate = policy.normalized_tax_rate
                tax_status = ValidityStatus.LOW_CONFIDENCE
                tax_note = "Observed ETR outside plausible range; used configured normalized_tax_rate."
                metrics["effective_tax_rate"] = _metric(
                    "effective_tax_rate",
                    obs_tax_rate,
                    "RATIO",
                    ValidityStatus.OUTLIER_REVIEW,
                    confidence_note=tax_note,
                    refs=["income_statement.income_tax_expense", "income_statement.profit_before_tax"],
                )
            else:
                metrics["effective_tax_rate"] = _metric(
                    "effective_tax_rate",
                    obs_tax_rate,
                    "RATIO",
                    ValidityStatus.NOT_INTERPRETABLE,
                    confidence_note="Observed ETR outside plausible range and no normalized_tax_rate approved.",
                    refs=["income_statement.income_tax_expense", "income_statement.profit_before_tax"],
                )
        elif policy.normalized_tax_rate is not None:
            selected_tax_rate = policy.normalized_tax_rate
            tax_status = ValidityStatus.LOW_CONFIDENCE
            tax_note = "PBT <= 0; used configured normalized_tax_rate without assuming tax-loss cash benefit."
            metrics["effective_tax_rate"] = _metric(
                "effective_tax_rate",
                None,
                "RATIO",
                ValidityStatus.NOT_INTERPRETABLE,
                confidence_note=tax_note,
            )
        else:
            metrics["effective_tax_rate"] = _metric(
                "effective_tax_rate",
                None,
                "RATIO",
                ValidityStatus.NOT_INTERPRETABLE,
                confidence_note="profit_before_tax <= 0; effective tax rate not interpretable.",
            )
    elif policy.normalized_tax_rate is not None:
        selected_tax_rate = policy.normalized_tax_rate
        tax_status = ValidityStatus.LOW_CONFIDENCE
        tax_note = "Used configured normalized_tax_rate because ETR inputs were missing."
        metrics["effective_tax_rate"] = _metric(
            "effective_tax_rate", None, "RATIO", ValidityStatus.MISSING_INPUT
        )
    else:
        metrics["effective_tax_rate"] = _metric(
            "effective_tax_rate", None, "RATIO", ValidityStatus.MISSING_INPUT
        )

    nopat: Optional[float] = None
    if inc.ebit is not None and selected_tax_rate is not None:
        nopat = inc.ebit * (1.0 - selected_tax_rate)
        metrics["nopat"] = _metric(
            "nopat",
            nopat,
            "INR_CRORE",
            tax_status,
            confidence_note=tax_note,
            refs=["income_statement.ebit"],
        )
    else:
        metrics["nopat"] = _metric(
            "nopat",
            None,
            "INR_CRORE",
            ValidityStatus.MISSING_INPUT if inc.ebit is None or selected_tax_rate is None else ValidityStatus.NOT_INTERPRETABLE,
        )

    curr_ic = (
        curr_selected_debt + ctx.balance.total_equity - curr_unrestricted_cash
        if curr_selected_debt is not None
        and ctx.balance.total_equity is not None
        and curr_unrestricted_cash is not None
        else None
    )
    prev_ic = (
        prev_selected_debt + ctx.prev_balance.total_equity - prev_unrestricted_cash
        if ctx.prev_balance is not None
        and prev_selected_debt is not None
        and ctx.prev_balance.total_equity is not None
        and prev_unrestricted_cash is not None
        else None
    )
    avg_ic, ic_status, ic_note = _compute_average_denominator(curr_ic, prev_ic, ctx)

    if ic_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        metrics["roic_pct"] = _metric("roic_pct", None, "PCT", ic_status, confidence_note=ic_note)
    elif avg_ic is None:
        metrics["roic_pct"] = _metric("roic_pct", None, "PCT", ValidityStatus.MISSING_INPUT)
    elif avg_ic <= 0.0:
        metrics["roic_pct"] = _metric(
            "roic_pct",
            None,
            "PCT",
            ValidityStatus.NOT_INTERPRETABLE,
            confidence_note="Invested capital denominator is zero or negative.",
        )
    elif nopat is None:
        metrics["roic_pct"] = _metric(
            "roic_pct",
            None,
            "PCT",
            metrics["effective_tax_rate"].validity_status if inc.ebit is not None else ValidityStatus.MISSING_INPUT,
        )
    else:
        roic_status = (
            ValidityStatus.LOW_CONFIDENCE
            if tax_status == ValidityStatus.LOW_CONFIDENCE or ic_status == ValidityStatus.LOW_CONFIDENCE
            else ValidityStatus.VALID
        )
        metrics["roic_pct"] = _divide_metric(
            "roic_pct",
            nopat,
            avg_ic,
            unit="PCT",
            scale=100.0,
            status_override=roic_status,
            confidence_note=tax_note or ic_note,
            refs=["income_statement.ebit", "balance_sheet.total_equity", "balance_sheet.cash_and_cash_equivalents"],
        )

    return metrics, issues


def _resolve_days_in_period(
    ctx: NormalizedFinancialContext,
) -> tuple[Optional[float], ValidityStatus, Optional[str]]:
    meta = ctx.request.current_metadata
    if meta.period_start is not None:
        days = float((meta.period_end - meta.period_start).days + 1)
        return days, ValidityStatus.VALID, f"actual_calendar_days={int(days)}"
    if meta.period_type in (PeriodType.ANNUAL, PeriodType.TTM):
        return 365.0, ValidityStatus.LOW_CONFIDENCE, "assumed_365_days_because_period_start_omitted"
    return None, ValidityStatus.MISSING_INPUT, "period_start required to determine days_in_period."


def _compute_single_period_efficiency(
    inc: IncomeStatementInputs,
    bs: BalanceSheetInputs,
    prev_bs: Optional[BalanceSheetInputs],
    *,
    ctx: NormalizedFinancialContext,
    days_in_period: Optional[float],
    days_status: ValidityStatus,
    days_note: Optional[str],
    check_prev_compat: bool = True,
) -> dict[str, FinancialMetricOutput]:
    out: dict[str, FinancialMetricOutput] = {}
    rev = inc.total_operating_revenue if inc.total_operating_revenue is not None else inc.revenue_from_operations

    # 07.1 Asset turnover
    if check_prev_compat:
        avg_assets, assets_status, assets_note = _compute_average_denominator(
            bs.total_assets,
            prev_bs.total_assets if prev_bs is not None else None,
            ctx,
        )
    else:
        avg_assets = bs.total_assets
        assets_status = ValidityStatus.LOW_CONFIDENCE if avg_assets is not None else ValidityStatus.MISSING_INPUT
        assets_note = "Prior closing balance used."
    if assets_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        out["asset_turnover"] = _metric("asset_turnover", None, "RATIO", assets_status, confidence_note=assets_note)
    else:
        out["asset_turnover"] = _divide_metric(
            "asset_turnover",
            rev,
            avg_assets,
            unit="RATIO",
            require_positive_denom=True,
            status_override=assets_status,
            confidence_note=assets_note,
        )

    # 07.2 Inventory turnover & 07.3 Inventory days
    if check_prev_compat:
        avg_inv, inv_status, inv_note = _compute_average_denominator(
            bs.inventory,
            prev_bs.inventory if prev_bs is not None else None,
            ctx,
        )
    else:
        avg_inv = bs.inventory
        inv_status = ValidityStatus.LOW_CONFIDENCE if avg_inv is not None else ValidityStatus.MISSING_INPUT
        inv_note = None

    if inc.cost_of_goods_sold is None:
        out["inventory_turnover"] = _metric(
            "inventory_turnover",
            None,
            "RATIO",
            ValidityStatus.NOT_APPLICABLE,
            confidence_note="COGS missing; never substitute revenue (Section 07.2).",
        )
        out["inventory_days"] = _metric(
            "inventory_days", None, "DAYS", ValidityStatus.NOT_APPLICABLE
        )
    elif inv_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        out["inventory_turnover"] = _metric("inventory_turnover", None, "RATIO", inv_status)
        out["inventory_days"] = _metric("inventory_days", None, "DAYS", inv_status)
    else:
        out["inventory_turnover"] = _divide_metric(
            "inventory_turnover",
            inc.cost_of_goods_sold,
            avg_inv,
            unit="RATIO",
            require_positive_denom=True,
            status_override=inv_status,
            confidence_note=inv_note,
        )
        if days_in_period is None:
            out["inventory_days"] = _metric(
                "inventory_days", None, "DAYS", days_status, confidence_note=days_note
            )
        else:
            day_override = (
                ValidityStatus.LOW_CONFIDENCE
                if ValidityStatus.LOW_CONFIDENCE in (inv_status, days_status)
                else ValidityStatus.VALID
            )
            out["inventory_days"] = _divide_metric(
                "inventory_days",
                avg_inv,
                inc.cost_of_goods_sold,
                unit="DAYS",
                scale=days_in_period,
                require_positive_denom=True,
                status_override=day_override,
                confidence_note=days_note or inv_note,
            )

    # 07.4 Receivables days (credit_sales preferred, else explicitly labelled revenue proxy)
    if check_prev_compat:
        avg_rec, rec_status, rec_note = _compute_average_denominator(
            bs.trade_receivables,
            prev_bs.trade_receivables if prev_bs is not None else None,
            ctx,
        )
    else:
        avg_rec = bs.trade_receivables
        rec_status = ValidityStatus.LOW_CONFIDENCE if avg_rec is not None else ValidityStatus.MISSING_INPUT
        rec_note = None

    using_credit_sales = inc.credit_sales is not None
    rec_sales = inc.credit_sales if using_credit_sales else rev
    rec_key = "receivables_days" if using_credit_sales else "receivables_days_revenue_proxy"
    if rec_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        out[rec_key] = _metric(rec_key, None, "DAYS", rec_status)
    elif days_in_period is None:
        out[rec_key] = _metric(rec_key, None, "DAYS", days_status, confidence_note=days_note)
    else:
        rec_override = (
            ValidityStatus.LOW_CONFIDENCE
            if (not using_credit_sales or ValidityStatus.LOW_CONFIDENCE in (rec_status, days_status))
            else ValidityStatus.VALID
        )
        out[rec_key] = _divide_metric(
            rec_key,
            avg_rec,
            rec_sales,
            unit="DAYS",
            scale=days_in_period,
            require_positive_denom=True,
            status_override=rec_override,
            confidence_note=None if using_credit_sales else "credit_sales unavailable; operating revenue proxy used per Section 07.4.",
        )

    # 07.5 Payables days (credit_purchases preferred, else explicitly labelled COGS proxy)
    if check_prev_compat:
        avg_pay, pay_status, pay_note = _compute_average_denominator(
            bs.trade_payables,
            prev_bs.trade_payables if prev_bs is not None else None,
            ctx,
        )
    else:
        avg_pay = bs.trade_payables
        pay_status = ValidityStatus.LOW_CONFIDENCE if avg_pay is not None else ValidityStatus.MISSING_INPUT
        pay_note = None

    using_credit_purch = inc.credit_purchases is not None
    pay_denom = inc.credit_purchases if using_credit_purch else inc.cost_of_goods_sold
    pay_key = "payables_days" if using_credit_purch else "payables_days_cogs_proxy"
    if pay_denom is None and not using_credit_purch:
        out[pay_key] = _metric(
            pay_key,
            None,
            "DAYS",
            ValidityStatus.NOT_APPLICABLE,
            confidence_note="Both credit_purchases and COGS unavailable.",
        )
    elif pay_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        out[pay_key] = _metric(pay_key, None, "DAYS", pay_status)
    elif days_in_period is None:
        out[pay_key] = _metric(pay_key, None, "DAYS", days_status, confidence_note=days_note)
    else:
        pay_override = (
            ValidityStatus.LOW_CONFIDENCE
            if (not using_credit_purch or ValidityStatus.LOW_CONFIDENCE in (pay_status, days_status))
            else ValidityStatus.VALID
        )
        out[pay_key] = _divide_metric(
            pay_key,
            avg_pay,
            pay_denom,
            unit="DAYS",
            scale=days_in_period,
            require_positive_denom=True,
            status_override=pay_override,
            confidence_note=None if using_credit_purch else "credit_purchases unavailable; COGS proxy used per Section 07.5.",
        )

    # 07.6 Cash conversion cycle
    inv_d = out["inventory_days"].value
    rec_d = out[rec_key].value
    pay_d = out[pay_key].value
    if inv_d is not None and rec_d is not None and pay_d is not None:
        ccc = inv_d + rec_d - pay_d
        ccc_status = (
            ValidityStatus.LOW_CONFIDENCE
            if any(
                m.validity_status == ValidityStatus.LOW_CONFIDENCE
                for m in (out["inventory_days"], out[rec_key], out[pay_key])
            )
            else ValidityStatus.VALID
        )
        out["cash_conversion_cycle_days"] = _metric(
            "cash_conversion_cycle_days",
            ccc,
            "DAYS",
            ccc_status,
            confidence_note="Negative CCC preserved as valid cash-generative cycle.",
        )
    else:
        out["cash_conversion_cycle_days"] = _metric(
            "cash_conversion_cycle_days", None, "DAYS", ValidityStatus.MISSING_INPUT
        )

    return out


def compute_operating_efficiency_metrics(
    ctx: NormalizedFinancialContext,
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue]]:
    """Compute Section 07 operating efficiency, CCC, and working-capital days changes."""
    issues: list[ValidationIssue] = []
    days_in_period, days_status, days_note = _resolve_days_in_period(ctx)

    metrics = _compute_single_period_efficiency(
        ctx.income,
        ctx.balance,
        ctx.prev_balance,
        ctx=ctx,
        days_in_period=days_in_period,
        days_status=days_status,
        days_note=days_note,
        check_prev_compat=True,
    )

    if (
        ctx.prev_income is not None
        and ctx.prev_balance is not None
        and ctx.prev_basis_compatible
        and ctx.prev_period_compatible
    ):
        prev_meta = ctx.request.previous_metadata
        if prev_meta is not None and prev_meta.period_start is not None:
            prev_days = float((prev_meta.period_end - prev_meta.period_start).days + 1)
            prev_days_status = ValidityStatus.VALID
        else:
            prev_days = days_in_period
            prev_days_status = days_status

        prev_eff = _compute_single_period_efficiency(
            ctx.prev_income,
            ctx.prev_balance,
            None,
            ctx=ctx,
            days_in_period=prev_days,
            days_status=prev_days_status,
            days_note="Prior period closing balance used for trend delta.",
            check_prev_compat=False,
        )

        for key in ("inventory_days", "cash_conversion_cycle_days"):
            if metrics[key].value is not None and prev_eff[key].value is not None:
                metrics[f"{key}_change"] = _metric(
                    f"{key}_change",
                    metrics[key].value - prev_eff[key].value,
                    "DAYS",
                    ValidityStatus.LOW_CONFIDENCE,
                )

        curr_rec_key = "receivables_days" if "receivables_days" in metrics else "receivables_days_revenue_proxy"
        prev_rec_key = "receivables_days" if "receivables_days" in prev_eff else "receivables_days_revenue_proxy"
        if curr_rec_key == prev_rec_key and metrics[curr_rec_key].value is not None and prev_eff[prev_rec_key].value is not None:
            metrics["receivables_days_change"] = _metric(
                "receivables_days_change",
                metrics[curr_rec_key].value - prev_eff[prev_rec_key].value,
                "DAYS",
                ValidityStatus.LOW_CONFIDENCE,
            )

        curr_pay_key = "payables_days" if "payables_days" in metrics else "payables_days_cogs_proxy"
        prev_pay_key = "payables_days" if "payables_days" in prev_eff else "payables_days_cogs_proxy"
        if curr_pay_key == prev_pay_key and metrics[curr_pay_key].value is not None and prev_eff[prev_pay_key].value is not None:
            metrics["payables_days_change"] = _metric(
                "payables_days_change",
                metrics[curr_pay_key].value - prev_eff[prev_pay_key].value,
                "DAYS",
                ValidityStatus.LOW_CONFIDENCE,
            )

    return metrics, issues


def _compute_revenue_consistency(
    ctx: NormalizedFinancialContext,
) -> tuple[Optional[RevenueConsistencySummary], list[ValidationIssue]]:
    points = ctx.normalized_annual_revenues
    if points is None:
        return None, []

    issues: list[ValidationIssue] = []
    sorted_pts = sorted(points, key=lambda item: item[0])  # chronological
    comparability = any(item[2] for item in sorted_pts)
    n = len(sorted_pts)
    valid_count = sum(1 for _, rev, _ in sorted_pts if rev is not None and rev >= 0.0)
    completeness_pct = (valid_count / n) * 100.0 if n > 0 else None

    yoy_series: list[Optional[float]] = []
    pos_years = 0
    neg_years = 0
    for (_, prev_r, _), (_, curr_r, _) in zip(sorted_pts[:-1], sorted_pts[1:]):
        if prev_r is None or curr_r is None or prev_r <= 0.0 or curr_r < 0.0:
            yoy_series.append(None)
        else:
            yoy = ((curr_r - prev_r) / prev_r) * 100.0
            yoy_series.append(yoy)
            if yoy > 0.0:
                pos_years += 1
            elif yoy < 0.0:
                neg_years += 1

    valid_yoy = [v for v in yoy_series if v is not None]
    growth_vol: Optional[float] = None
    if len(valid_yoy) >= 2:
        mean_g = sum(valid_yoy) / len(valid_yoy)
        growth_vol = math.sqrt(sum((g - mean_g) ** 2 for g in valid_yoy) / (len(valid_yoy) - 1))

    def _window_cagr(years_required: int) -> Optional[float]:
        if len(sorted_pts) < years_required + 1:
            return None
        window = sorted_pts[-(years_required + 1) :]
        if any(r is None or r <= 0.0 for _, r, _ in window):
            return None
        start_val = window[0][1]
        end_val = window[-1][1]
        assert start_val is not None and end_val is not None
        return (((end_val / start_val) ** (1.0 / years_required)) - 1.0) * 100.0

    cagr_3y = _window_cagr(3)
    cagr_5y = _window_cagr(5)

    # Check consecutive decline in last 2 YoY intervals
    if len(yoy_series) >= 2 and yoy_series[-1] is not None and yoy_series[-2] is not None:
        if yoy_series[-1] < 0.0 and yoy_series[-2] < 0.0:
            issues.append(
                ValidationIssue(
                    code="REVENUE_DECLINE_REPEAT",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.HIGH,
                    message="Revenue declined for 2 consecutive annual periods.",
                    field_names=["historical_annual_revenues"],
                    observed_value=yoy_series[-1],
                )
            )

    summary = RevenueConsistencySummary(
        revenue_growth_yoy_series=yoy_series,
        revenue_cagr_3y_pct=cagr_3y,
        revenue_cagr_5y_pct=cagr_5y,
        revenue_positive_growth_years=pos_years,
        revenue_negative_growth_years=neg_years,
        revenue_growth_volatility=growth_vol,
        revenue_series_completeness_pct=completeness_pct,
        comparability_flag=comparability,
        validity_status=ValidityStatus.LOW_CONFIDENCE if comparability else ValidityStatus.VALID,
    )
    return summary, issues


def compute_growth_and_quality_metrics(
    ctx: NormalizedFinancialContext,
    *,
    curr_profitability: dict[str, FinancialMetricOutput],
    efficiency_metrics: dict[str, FinancialMetricOutput],
    leverage_issues: list[ValidationIssue],
    curr_selected_debt: Optional[float],
    prev_selected_debt: Optional[float],
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue], Optional[RevenueConsistencySummary]]:
    """Compute Section 06.6 consecutive cash-flow warnings and Section 08 growth/quality metrics."""
    growth: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []
    policy = ctx.request.policy

    curr_ocf = ctx.cash_flow.cash_flow_from_operations if ctx.cash_flow is not None else None
    curr_capex = ctx.cash_flow.capital_expenditure if ctx.cash_flow is not None else None
    prev_ocf = ctx.prev_cash_flow.cash_flow_from_operations if ctx.prev_cash_flow is not None else None
    prev_capex = ctx.prev_cash_flow.capital_expenditure if ctx.prev_cash_flow is not None else None

    # 06.6 Consecutive cash-flow warnings
    lev_codes = {i.code for i in leverage_issues}
    if curr_ocf is not None and curr_ocf < 0.0 and (
        "INTEREST_COVERAGE_PRESSURE" in lev_codes or "NET_DEBT_TO_EBITDA_ELEVATED" in lev_codes
    ):
        issues.append(
            ValidationIssue(
                code="CASH_FLOW_AND_DEBT_STRESS",
                status=ValidityStatus.OUTLIER_REVIEW,
                severity=IssueSeverity.HIGH,
                message="Negative operating cash flow coincides with elevated debt or interest-coverage pressure.",
                field_names=["cash_flow.cash_flow_from_operations"],
                observed_value=curr_ocf,
            )
        )

    if ctx.prev_basis_compatible and ctx.prev_period_compatible:
        if curr_ocf is not None and prev_ocf is not None and curr_ocf < 0.0 and prev_ocf < 0.0:
            issues.append(
                ValidationIssue(
                    code="PERSISTENT_NEGATIVE_OPERATING_CASH_FLOW",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.HIGH,
                    message="Operating cash flow negative for 2 consecutive comparable periods.",
                    field_names=["cash_flow.cash_flow_from_operations", "previous_cash_flow.cash_flow_from_operations"],
                )
            )
            if (
                ctx.income.profit_after_tax is not None
                and ctx.income.profit_after_tax > 0.0
                and ctx.prev_income is not None
                and ctx.prev_income.profit_after_tax is not None
                and ctx.prev_income.profit_after_tax > 0.0
            ):
                issues.append(
                    ValidationIssue(
                        code="EARNINGS_CASH_CONVERSION_STRESS",
                        status=ValidityStatus.OUTLIER_REVIEW,
                        severity=IssueSeverity.HIGH,
                        message="Positive PAT alongside negative operating cash flow for 2 consecutive comparable periods.",
                        field_names=["income_statement.profit_after_tax", "cash_flow.cash_flow_from_operations"],
                    )
                )

        if (
            curr_ocf is not None
            and curr_capex is not None
            and curr_capex >= 0.0
            and prev_ocf is not None
            and prev_capex is not None
            and prev_capex >= 0.0
            and (curr_ocf - curr_capex) < 0.0
            and (prev_ocf - prev_capex) < 0.0
        ):
            issues.append(
                ValidationIssue(
                    code="PERSISTENT_NEGATIVE_FCF",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.MEDIUM,
                    message="Free cash flow negative for 2 consecutive comparable periods.",
                    field_names=["cash_flow.cash_flow_from_operations", "cash_flow.capital_expenditure"],
                )
            )

    # 08.1 Revenue YoY growth & 03.9 margin percentage-point change
    curr_rev, _, _ = _resolve_operating_revenue(ctx)
    prev_rev = (
        (
            ctx.prev_income.total_operating_revenue
            if ctx.prev_income.total_operating_revenue is not None
            else ctx.prev_income.revenue_from_operations
        )
        if ctx.prev_income is not None
        else None
    )

    rev_growth_val: Optional[float] = None
    if ctx.prev_income is not None:
        if not ctx.prev_basis_compatible:
            growth["revenue_growth_yoy_pct"] = _metric(
                "revenue_growth_yoy_pct", None, "PCT", ValidityStatus.BASIS_MISMATCH
            )
        elif not ctx.prev_period_compatible:
            growth["revenue_growth_yoy_pct"] = _metric(
                "revenue_growth_yoy_pct", None, "PCT", ValidityStatus.PERIOD_MISMATCH
            )
        elif prev_rev is None or curr_rev is None:
            growth["revenue_growth_yoy_pct"] = _metric(
                "revenue_growth_yoy_pct", None, "PCT", ValidityStatus.MISSING_INPUT
            )
        elif prev_rev == 0.0:
            growth["revenue_growth_yoy_pct"] = _metric(
                "revenue_growth_yoy_pct", None, "PCT", ValidityStatus.NOT_INTERPRETABLE
            )
        elif prev_rev < 0.0 or curr_rev < 0.0:
            growth["revenue_growth_yoy_pct"] = _metric(
                "revenue_growth_yoy_pct", None, "PCT", ValidityStatus.INVALID_INPUT
            )
        else:
            rev_growth_val = ((curr_rev - prev_rev) / prev_rev) * 100.0
            growth["revenue_growth_yoy_pct"] = _metric(
                "revenue_growth_yoy_pct",
                rev_growth_val,
                "PCT",
                ValidityStatus.VALID,
                refs=["income_statement.total_operating_revenue", "previous_income_statement.total_operating_revenue"],
            )

        # Net profit margin YoY change (pp)
        curr_npm = curr_profitability["net_profit_margin_pct"].value
        if (
            ctx.prev_basis_compatible
            and ctx.prev_period_compatible
            and curr_npm is not None
            and ctx.prev_income.profit_after_tax is not None
            and prev_rev is not None
            and prev_rev > 0.0
        ):
            prev_npm = (ctx.prev_income.profit_after_tax / prev_rev) * 100.0
            npm_delta = curr_npm - prev_npm
            growth["net_profit_margin_change_pp"] = _metric(
                "net_profit_margin_change_pp", npm_delta, "PP", ValidityStatus.VALID
            )
            if npm_delta < -policy.margin_compression_pp_threshold:
                issues.append(
                    ValidationIssue(
                        code="MARGIN_COMPRESSION",
                        status=ValidityStatus.OUTLIER_REVIEW,
                        severity=IssueSeverity.MEDIUM,
                        message=(
                            f"Net profit margin compressed by {-npm_delta:.2f} pp "
                            f"(threshold {policy.margin_compression_pp_threshold:.2f} pp)."
                        ),
                        field_names=["income_statement.profit_after_tax"],
                        observed_value=npm_delta,
                        threshold=-policy.margin_compression_pp_threshold,
                    )
                )

        # 08.5 Growth Quality Indicators
        if rev_growth_val is not None and rev_growth_val > 0.0:
            if (
                ctx.income.profit_after_tax is not None
                and ctx.prev_income.profit_after_tax is not None
                and ctx.income.profit_after_tax < ctx.prev_income.profit_after_tax
            ):
                issues.append(
                    ValidationIssue(
                        code="REVENUE_UP_PAT_DOWN",
                        status=ValidityStatus.OUTLIER_REVIEW,
                        severity=IssueSeverity.MEDIUM,
                        message="Revenue increased YoY while PAT declined.",
                        field_names=["income_statement.profit_after_tax"],
                    )
                )
            if curr_ocf is not None and prev_ocf is not None and curr_ocf < prev_ocf:
                issues.append(
                    ValidationIssue(
                        code="REVENUE_UP_OCF_DOWN",
                        status=ValidityStatus.OUTLIER_REVIEW,
                        severity=IssueSeverity.MEDIUM,
                        message="Revenue increased YoY while operating cash flow declined.",
                        field_names=["cash_flow.cash_flow_from_operations"],
                    )
                )
            rec_delta = efficiency_metrics.get("receivables_days_change")
            if rec_delta is not None and rec_delta.value is not None:
                if rec_delta.value > policy.receivables_days_deterioration_threshold:
                    issues.append(
                        ValidationIssue(
                            code="GROWTH_WITH_RISING_RECEIVABLES",
                            status=ValidityStatus.OUTLIER_REVIEW,
                            severity=IssueSeverity.MEDIUM,
                            message=(
                                f"Revenue grew while receivables days worsened by {rec_delta.value:.2f} days."
                            ),
                            field_names=["balance_sheet.trade_receivables"],
                            observed_value=rec_delta.value,
                            threshold=policy.receivables_days_deterioration_threshold,
                        )
                    )
            if (
                curr_selected_debt is not None
                and prev_selected_debt is not None
                and prev_selected_debt > 0.0
            ):
                debt_growth_pct = ((curr_selected_debt - prev_selected_debt) / prev_selected_debt) * 100.0
                if debt_growth_pct > rev_growth_val + policy.debt_growth_excess_pct_threshold:
                    issues.append(
                        ValidationIssue(
                            code="GROWTH_WITH_RISING_DEBT",
                            status=ValidityStatus.OUTLIER_REVIEW,
                            severity=IssueSeverity.MEDIUM,
                            message=(
                                f"Debt grew ({debt_growth_pct:.2f}%) materially faster than revenue ({rev_growth_val:.2f}%)."
                            ),
                            field_names=["balance_sheet.total_borrowings_reported"],
                            observed_value=debt_growth_pct - rev_growth_val,
                            threshold=policy.debt_growth_excess_pct_threshold,
                        )
                    )

    consistency_summary, consistency_issues = _compute_revenue_consistency(ctx)
    issues.extend(consistency_issues)
    return growth, issues, consistency_summary
