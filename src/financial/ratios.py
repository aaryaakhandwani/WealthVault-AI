"""Fundamental profitability, liquidity, leverage, cash-flow, and valuation ratios."""

from __future__ import annotations

from typing import Optional

from src.financial.enums import IssueSeverity, PeriodType, ProfitabilityTrendLabel, ValidityStatus
from src.financial.normalization import NormalizedFinancialContext
from src.financial.schemas import (
    BalanceSheetInputs,
    FinancialMetricOutput,
    FinancialPolicyConfig,
    ValidationIssue,
)


def _clean_zero(value: float) -> float:
    return 0.0 if value == 0.0 else float(value)


def _metric(
    name: str,
    value: Optional[float],
    unit: str,
    status: ValidityStatus,
    *,
    confidence_note: Optional[str] = None,
    label: Optional[str] = None,
    refs: Optional[list[str]] = None,
    issues: Optional[list[ValidationIssue]] = None,
) -> FinancialMetricOutput:
    return FinancialMetricOutput(
        metric_name=name,
        value=None if value is None else _clean_zero(value),
        unit=unit,
        validity_status=status,
        confidence_note=confidence_note,
        label=label,
        input_references=refs or [],
        validation_issues=issues or [],
    )


def _resolve_operating_revenue(ctx: NormalizedFinancialContext) -> tuple[Optional[float], list[str], Optional[str]]:
    if ctx.income.total_operating_revenue is not None:
        return (
            ctx.income.total_operating_revenue,
            ["income_statement.total_operating_revenue"],
            None,
        )
    if ctx.income.revenue_from_operations is not None:
        return (
            ctx.income.revenue_from_operations,
            ["income_statement.revenue_from_operations"],
            "Used revenue_from_operations because total_operating_revenue was not supplied.",
        )
    return None, [], None


def _divide_metric(
    name: str,
    numerator: Optional[float],
    denominator: Optional[float],
    *,
    unit: str,
    scale: float = 1.0,
    require_positive_denom: bool = True,
    zero_denom_status: ValidityStatus = ValidityStatus.NOT_INTERPRETABLE,
    refs: Optional[list[str]] = None,
    status_override: Optional[ValidityStatus] = None,
    confidence_note: Optional[str] = None,
    issues: Optional[list[ValidationIssue]] = None,
) -> FinancialMetricOutput:
    if numerator is None or denominator is None:
        missing_status = (
            ValidityStatus.INVALID_INPUT
            if status_override == ValidityStatus.INVALID_INPUT
            else ValidityStatus.MISSING_INPUT
        )
        return _metric(name, None, unit, missing_status, refs=refs)

    if denominator == 0.0:
        return _metric(
            name,
            None,
            unit,
            zero_denom_status,
            confidence_note="Denominator is zero.",
            refs=refs,
            issues=issues,
        )
    if require_positive_denom and denominator < 0.0:
        return _metric(
            name,
            None,
            unit,
            ValidityStatus.NOT_INTERPRETABLE,
            confidence_note="Denominator is negative; ratio is not interpretable for ordinary scoring.",
            refs=refs,
            issues=issues,
        )

    raw_val = (numerator / denominator) * scale
    status = status_override or ValidityStatus.VALID
    return _metric(
        name,
        raw_val,
        unit,
        status,
        confidence_note=confidence_note,
        refs=refs,
        issues=issues,
    )


def _resolve_ebitda(
    ctx: NormalizedFinancialContext,
) -> tuple[Optional[float], ValidityStatus, Optional[str], list[str], list[ValidationIssue]]:
    """Resolve derived/reported EBITDA with disagreement detection (Section 03.2)."""
    derived: Optional[float] = None
    if ctx.income.ebit is not None and ctx.income.depreciation_amortisation is not None:
        derived = ctx.income.ebit + ctx.income.depreciation_amortisation

    reported = ctx.income.reported_ebitda
    issues: list[ValidationIssue] = []

    if derived is not None and reported is not None:
        rel_diff = abs(reported - derived) / max(abs(derived), 1.0)
        if rel_diff > ctx.request.policy.ebitda_disagreement_rel_tolerance:
            issue = ValidationIssue(
                code="EBITDA_REPORTED_VS_DERIVED_DISAGREEMENT",
                status=ValidityStatus.OUTLIER_REVIEW,
                severity=IssueSeverity.MEDIUM,
                message=(
                    f"Reported EBITDA ({reported:.4f}) disagrees with EBIT + D&A "
                    f"({derived:.4f}) by {rel_diff * 100:.2f}%."
                ),
                field_names=[
                    "income_statement.reported_ebitda",
                    "income_statement.ebit",
                    "income_statement.depreciation_amortisation",
                ],
                observed_value=rel_diff,
                threshold=ctx.request.policy.ebitda_disagreement_rel_tolerance,
            )
            issues.append(issue)
            return (
                derived,
                ValidityStatus.OUTLIER_REVIEW,
                "Used derived_ebitda (ebit + depreciation_amortisation); reported_ebitda differs materially.",
                [
                    "income_statement.ebit",
                    "income_statement.depreciation_amortisation",
                    "income_statement.reported_ebitda",
                ],
                issues,
            )
        return (
            derived,
            ValidityStatus.VALID,
            "Derived EBITDA reconciles with reported EBITDA within tolerance.",
            ["income_statement.ebit", "income_statement.depreciation_amortisation"],
            issues,
        )

    if derived is not None:
        return (
            derived,
            ValidityStatus.VALID,
            None,
            ["income_statement.ebit", "income_statement.depreciation_amortisation"],
            issues,
        )
    if reported is not None:
        return (
            reported,
            ValidityStatus.LOW_CONFIDENCE,
            "Used reported_ebitda because ebit or depreciation_amortisation was unavailable.",
            ["income_statement.reported_ebitda"],
            issues,
        )
    return None, ValidityStatus.MISSING_INPUT, None, [], issues


def _compute_average_denominator(
    curr_val: Optional[float],
    prev_val: Optional[float],
    ctx: NormalizedFinancialContext,
) -> tuple[Optional[float], ValidityStatus, Optional[str]]:
    """Prefer average balance when prior period is valid & compatible (Section 00.2, 03.5)."""
    if curr_val is None:
        return None, ValidityStatus.MISSING_INPUT, None
    if not ctx.prev_basis_compatible:
        return None, ValidityStatus.BASIS_MISMATCH, "Previous statement basis mismatches current period."
    if not ctx.prev_period_compatible:
        return None, ValidityStatus.PERIOD_MISMATCH, "Previous statement period is incompatible."
    if prev_val is not None:
        return (curr_val + prev_val) / 2.0, ValidityStatus.VALID, None
    return (
        curr_val,
        ValidityStatus.LOW_CONFIDENCE,
        "Used closing balance because prior-period balance was not supplied.",
    )


def compute_profitability_metrics(
    ctx: NormalizedFinancialContext,
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue], Optional[float], ValidityStatus]:
    """Compute Section 03 profitability metrics and special-case growth labels."""
    metrics: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []

    # 03.1 Gross profit & margin
    rev_ops = ctx.income.revenue_from_operations
    cogs = ctx.income.cost_of_goods_sold
    if cogs is None:
        metrics["gross_profit"] = _metric(
            "gross_profit",
            None,
            "INR_CRORE",
            ValidityStatus.NOT_APPLICABLE,
            confidence_note="COGS not separately disclosed; omitted per Section 03.1.",
            refs=["income_statement.cost_of_goods_sold"],
        )
        metrics["gross_margin_pct"] = _metric(
            "gross_margin_pct",
            None,
            "PCT",
            ValidityStatus.NOT_APPLICABLE,
            confidence_note="COGS not separately disclosed; omitted per Section 03.1.",
            refs=["income_statement.cost_of_goods_sold"],
        )
    elif rev_ops is None:
        metrics["gross_profit"] = _metric(
            "gross_profit", None, "INR_CRORE", ValidityStatus.MISSING_INPUT
        )
        metrics["gross_margin_pct"] = _metric(
            "gross_margin_pct", None, "PCT", ValidityStatus.MISSING_INPUT
        )
    elif rev_ops < 0.0:
        metrics["gross_profit"] = _metric(
            "gross_profit",
            None,
            "INR_CRORE",
            ValidityStatus.INVALID_INPUT,
            refs=["income_statement.revenue_from_operations"],
        )
        metrics["gross_margin_pct"] = _metric(
            "gross_margin_pct",
            None,
            "PCT",
            ValidityStatus.INVALID_INPUT,
            refs=["income_statement.revenue_from_operations"],
        )
    else:
        gp = rev_ops - cogs
        gp_refs = ["income_statement.revenue_from_operations", "income_statement.cost_of_goods_sold"]
        metrics["gross_profit"] = _metric("gross_profit", gp, "INR_CRORE", ValidityStatus.VALID, refs=gp_refs)
        metrics["gross_margin_pct"] = _divide_metric(
            "gross_margin_pct", gp, rev_ops, unit="PCT", scale=100.0, refs=gp_refs
        )

    # 03.2 EBITDA & margin
    op_rev, op_rev_refs, rev_note = _resolve_operating_revenue(ctx)
    ebitda_val, ebitda_status, ebitda_note, ebitda_refs, ebitda_issues = _resolve_ebitda(ctx)
    issues.extend(ebitda_issues)
    metrics["ebitda"] = _metric(
        "ebitda",
        ebitda_val,
        "INR_CRORE",
        ebitda_status,
        confidence_note=ebitda_note,
        refs=ebitda_refs,
        issues=ebitda_issues,
    )
    if op_rev is not None and op_rev < 0.0:
        metrics["ebitda_margin_pct"] = _metric(
            "ebitda_margin_pct", None, "PCT", ValidityStatus.INVALID_INPUT, refs=op_rev_refs
        )
        metrics["ebit_margin_pct"] = _metric(
            "ebit_margin_pct", None, "PCT", ValidityStatus.INVALID_INPUT, refs=op_rev_refs
        )
        metrics["net_profit_margin_pct"] = _metric(
            "net_profit_margin_pct", None, "PCT", ValidityStatus.INVALID_INPUT, refs=op_rev_refs
        )
    else:
        margin_status = ebitda_status if ebitda_status in (ValidityStatus.OUTLIER_REVIEW, ValidityStatus.LOW_CONFIDENCE) else ValidityStatus.VALID
        metrics["ebitda_margin_pct"] = _divide_metric(
            "ebitda_margin_pct",
            ebitda_val,
            op_rev,
            unit="PCT",
            scale=100.0,
            status_override=None if op_rev is None or op_rev == 0.0 else margin_status,
            confidence_note=ebitda_note or rev_note,
            refs=ebitda_refs + op_rev_refs,
        )
        # 03.3 EBIT margin
        metrics["ebit_margin_pct"] = _divide_metric(
            "ebit_margin_pct",
            ctx.income.ebit,
            op_rev,
            unit="PCT",
            scale=100.0,
            status_override=(
                ValidityStatus.LOW_CONFIDENCE if rev_note and op_rev and ctx.income.ebit is not None else ValidityStatus.VALID
            ),
            confidence_note=rev_note,
            refs=["income_statement.ebit"] + op_rev_refs,
        )
        # 03.4 Net profit margin (negative profit preserved)
        metrics["net_profit_margin_pct"] = _divide_metric(
            "net_profit_margin_pct",
            ctx.income.profit_after_tax,
            op_rev,
            unit="PCT",
            scale=100.0,
            status_override=(
                ValidityStatus.LOW_CONFIDENCE
                if rev_note and op_rev and ctx.income.profit_after_tax is not None
                else ValidityStatus.VALID
            ),
            confidence_note=rev_note,
            refs=["income_statement.profit_after_tax"] + op_rev_refs,
        )

    # 03.5 ROA
    avg_assets, assets_status, assets_note = _compute_average_denominator(
        ctx.balance.total_assets,
        ctx.prev_balance.total_assets if ctx.prev_balance is not None else None,
        ctx,
    )
    if assets_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        metrics["roa_pct"] = _metric(
            "roa_pct", None, "PCT", assets_status, confidence_note=assets_note
        )
    else:
        metrics["roa_pct"] = _divide_metric(
            "roa_pct",
            ctx.income.profit_after_tax,
            avg_assets,
            unit="PCT",
            scale=100.0,
            status_override=assets_status,
            confidence_note=assets_note,
            refs=["income_statement.profit_after_tax", "balance_sheet.total_assets"],
        )

    # 03.6 ROE (parent-attributable profit / parent-attributable equity only)
    avg_parent_eq, eq_status, eq_note = _compute_average_denominator(
        ctx.balance.equity_attributable_to_parent,
        ctx.prev_balance.equity_attributable_to_parent if ctx.prev_balance is not None else None,
        ctx,
    )
    if eq_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        metrics["roe_parent_pct"] = _metric(
            "roe_parent_pct", None, "PCT", eq_status, confidence_note=eq_note
        )
    else:
        metrics["roe_parent_pct"] = _divide_metric(
            "roe_parent_pct",
            ctx.income.profit_attributable_to_parent,
            avg_parent_eq,
            unit="PCT",
            scale=100.0,
            status_override=eq_status,
            confidence_note=eq_note,
            refs=[
                "income_statement.profit_attributable_to_parent",
                "balance_sheet.equity_attributable_to_parent",
            ],
        )

    avg_total_eq, total_eq_status, total_eq_note = _compute_average_denominator(
        ctx.balance.total_equity,
        ctx.prev_balance.total_equity if ctx.prev_balance is not None else None,
        ctx,
    )
    if total_eq_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        metrics["roe_total_equity_pct"] = _metric(
            "roe_total_equity_pct", None, "PCT", total_eq_status, confidence_note=total_eq_note
        )
    else:
        metrics["roe_total_equity_pct"] = _divide_metric(
            "roe_total_equity_pct",
            ctx.income.profit_after_tax,
            avg_total_eq,
            unit="PCT",
            scale=100.0,
            status_override=total_eq_status,
            confidence_note=total_eq_note,
            refs=["income_statement.profit_after_tax", "balance_sheet.total_equity"],
        )

    # 03.7 ROCE (capital_employed = total_assets - current_liabilities)
    curr_ce = (
        ctx.balance.total_assets - ctx.balance.current_liabilities
        if ctx.balance.total_assets is not None and ctx.balance.current_liabilities is not None
        else None
    )
    prev_ce = (
        ctx.prev_balance.total_assets - ctx.prev_balance.current_liabilities
        if ctx.prev_balance is not None
        and ctx.prev_balance.total_assets is not None
        and ctx.prev_balance.current_liabilities is not None
        else None
    )
    avg_ce, ce_status, ce_note = _compute_average_denominator(curr_ce, prev_ce, ctx)
    if ce_status in (ValidityStatus.BASIS_MISMATCH, ValidityStatus.PERIOD_MISMATCH):
        metrics["roce_pct"] = _metric(
            "roce_pct", None, "PCT", ce_status, confidence_note=ce_note
        )
    else:
        metrics["roce_pct"] = _divide_metric(
            "roce_pct",
            ctx.income.ebit,
            avg_ce,
            unit="PCT",
            scale=100.0,
            status_override=ce_status,
            confidence_note=ce_note,
            refs=[
                "income_statement.ebit",
                "balance_sheet.total_assets",
                "balance_sheet.current_liabilities",
            ],
        )

    # 03.9 Profit growth & special-case turnaround labels
    if ctx.prev_income is not None:
        curr_pat = ctx.income.profit_after_tax
        prev_pat = ctx.prev_income.profit_after_tax
        if not ctx.prev_basis_compatible:
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct", None, "PCT", ValidityStatus.BASIS_MISMATCH
            )
        elif not ctx.prev_period_compatible:
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct", None, "PCT", ValidityStatus.PERIOD_MISMATCH
            )
        elif curr_pat is None or prev_pat is None:
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct", None, "PCT", ValidityStatus.MISSING_INPUT
            )
        elif prev_pat == 0.0:
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct",
                None,
                "PCT",
                ValidityStatus.NOT_INTERPRETABLE,
                label=ProfitabilityTrendLabel.NOT_INTERPRETABLE.value,
            )
        elif prev_pat < 0.0 and curr_pat > 0.0:
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct",
                None,
                "PCT",
                ValidityStatus.NOT_INTERPRETABLE,
                label=ProfitabilityTrendLabel.LOSS_TO_PROFIT.value,
                confidence_note="Turnaround from loss to profit; ordinary YoY growth percentage omitted.",
                refs=["income_statement.profit_after_tax", "previous_income_statement.profit_after_tax"],
            )
        elif prev_pat > 0.0 and curr_pat < 0.0:
            growth = ((curr_pat - prev_pat) / abs(prev_pat)) * 100.0
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct",
                growth,
                "PCT",
                ValidityStatus.VALID,
                label=ProfitabilityTrendLabel.PROFIT_TO_LOSS.value,
                refs=["income_statement.profit_after_tax", "previous_income_statement.profit_after_tax"],
            )
        elif prev_pat < 0.0 and curr_pat <= 0.0:
            growth = ((curr_pat - prev_pat) / abs(prev_pat)) * 100.0
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct",
                growth,
                "PCT",
                ValidityStatus.LOW_CONFIDENCE,
                label=ProfitabilityTrendLabel.LOSS_CONTINUED.value,
                confidence_note="Loss-to-loss signed change; do not interpret as ordinary growth.",
                refs=["income_statement.profit_after_tax", "previous_income_statement.profit_after_tax"],
            )
        else:
            growth = ((curr_pat - prev_pat) / abs(prev_pat)) * 100.0
            trend_label = (
                ProfitabilityTrendLabel.GROWTH.value
                if growth > 0.0
                else (ProfitabilityTrendLabel.DECLINE.value if growth < 0.0 else ProfitabilityTrendLabel.FLAT.value)
            )
            metrics["profit_growth_pct"] = _metric(
                "profit_growth_pct",
                growth,
                "PCT",
                ValidityStatus.VALID,
                label=trend_label,
                refs=["income_statement.profit_after_tax", "previous_income_statement.profit_after_tax"],
            )

    return metrics, issues, ebitda_val, ebitda_status


def compute_liquidity_metrics(
    ctx: NormalizedFinancialContext,
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue]]:
    """Compute Section 04 liquidity ratios and provisional screening flags."""
    metrics: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []
    policy = ctx.request.policy
    bs = ctx.balance

    # 04.1 Current ratio
    curr_ratio = _divide_metric(
        "current_ratio",
        bs.current_assets,
        bs.current_liabilities,
        unit="RATIO",
        require_positive_denom=True,
        refs=["balance_sheet.current_assets", "balance_sheet.current_liabilities"],
    )
    if curr_ratio.value is not None and curr_ratio.value < policy.current_ratio_low:
        flag = ValidationIssue(
            code="CURRENT_RATIO_BELOW_PROVISIONAL_BAND",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.MEDIUM,
            message=(
                f"current_ratio ({curr_ratio.value:.2f}x) is below provisional threshold "
                f"{policy.current_ratio_low:.2f}x."
            ),
            field_names=["balance_sheet.current_assets", "balance_sheet.current_liabilities"],
            observed_value=curr_ratio.value,
            threshold=policy.current_ratio_low,
        )
        issues.append(flag)
        curr_ratio.validation_issues.append(flag)
    metrics["current_ratio"] = curr_ratio

    # 04.2 Quick ratio (never assume missing inventory == 0)
    quick_assets = (
        bs.current_assets - bs.inventory
        if bs.current_assets is not None and bs.inventory is not None
        else None
    )
    quick_ratio = _divide_metric(
        "quick_ratio",
        quick_assets,
        bs.current_liabilities,
        unit="RATIO",
        require_positive_denom=True,
        refs=[
            "balance_sheet.current_assets",
            "balance_sheet.inventory",
            "balance_sheet.current_liabilities",
        ],
    )
    if quick_ratio.value is not None and quick_ratio.value < policy.quick_ratio_low:
        flag = ValidationIssue(
            code="QUICK_RATIO_BELOW_PROVISIONAL_BAND",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.LOW,
            message=(
                f"quick_ratio ({quick_ratio.value:.2f}x) is below provisional threshold "
                f"{policy.quick_ratio_low:.2f}x."
            ),
            field_names=["balance_sheet.current_assets", "balance_sheet.inventory"],
            observed_value=quick_ratio.value,
            threshold=policy.quick_ratio_low,
        )
        issues.append(flag)
        quick_ratio.validation_issues.append(flag)
    metrics["quick_ratio"] = quick_ratio

    # 04.3 Cash ratio
    cash_ratio = _divide_metric(
        "cash_ratio",
        bs.cash_and_cash_equivalents,
        bs.current_liabilities,
        unit="RATIO",
        require_positive_denom=True,
        refs=["balance_sheet.cash_and_cash_equivalents", "balance_sheet.current_liabilities"],
    )
    if cash_ratio.value is not None and cash_ratio.value < policy.cash_ratio_low:
        flag = ValidationIssue(
            code="CASH_RATIO_BELOW_PROVISIONAL_BAND",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.LOW,
            message=(
                f"cash_ratio ({cash_ratio.value:.2f}x) is below provisional threshold "
                f"{policy.cash_ratio_low:.2f}x."
            ),
            field_names=["balance_sheet.cash_and_cash_equivalents"],
            observed_value=cash_ratio.value,
            threshold=policy.cash_ratio_low,
        )
        issues.append(flag)
        cash_ratio.validation_issues.append(flag)
    metrics["cash_ratio"] = cash_ratio

    # 04.4 Net working capital
    op_rev, op_rev_refs, _ = _resolve_operating_revenue(ctx)
    if bs.current_assets is None or bs.current_liabilities is None:
        metrics["net_working_capital"] = _metric(
            "net_working_capital", None, "INR_CRORE", ValidityStatus.MISSING_INPUT
        )
        metrics["net_working_capital_to_revenue_pct"] = _metric(
            "net_working_capital_to_revenue_pct", None, "PCT", ValidityStatus.MISSING_INPUT
        )
    else:
        nwc = bs.current_assets - bs.current_liabilities
        metrics["net_working_capital"] = _metric(
            "net_working_capital",
            nwc,
            "INR_CRORE",
            ValidityStatus.VALID,
            refs=["balance_sheet.current_assets", "balance_sheet.current_liabilities"],
        )
        metrics["net_working_capital_to_revenue_pct"] = _divide_metric(
            "net_working_capital_to_revenue_pct",
            nwc,
            op_rev,
            unit="PCT",
            scale=100.0,
            refs=["balance_sheet.current_assets", "balance_sheet.current_liabilities"] + op_rev_refs,
        )

    return metrics, issues


def resolve_gross_debt_for_balance_sheet(
    bs: BalanceSheetInputs,
    *,
    include_leases: bool,
    policy: FinancialPolicyConfig,
) -> tuple[
    Optional[float],
    Optional[float],
    Optional[float],
    str,
    ValidityStatus,
    list[ValidationIssue],
]:
    """Resolve mutually exclusive gross debt excluding & including leases (Section 05.1)."""
    issues: list[ValidationIssue] = []

    borrow_parts = [
        bs.short_term_borrowings,
        bs.current_maturities_of_long_term_debt,
        bs.long_term_borrowings,
    ]
    available_borrow_parts = [v for v in borrow_parts if v is not None]
    component_ex_leases = sum(available_borrow_parts) if available_borrow_parts else None

    if component_ex_leases is not None and bs.total_borrowings_reported is not None:
        tolerance = max(
            policy.balance_sheet_abs_tolerance_cr,
            policy.balance_sheet_rel_tolerance * max(abs(bs.total_borrowings_reported), 1.0),
        )
        diff = abs(bs.total_borrowings_reported - component_ex_leases)
        if diff > tolerance:
            issues.append(
                ValidationIssue(
                    code="BORROWINGS_COMPONENT_MISMATCH",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.MEDIUM,
                    message=(
                        f"total_borrowings_reported ({bs.total_borrowings_reported:.4f}) disagrees with "
                        f"component borrowing sum ({component_ex_leases:.4f})."
                    ),
                    field_names=[
                        "balance_sheet.total_borrowings_reported",
                        "balance_sheet.short_term_borrowings",
                        "balance_sheet.long_term_borrowings",
                    ],
                    observed_value=diff,
                    threshold=tolerance,
                )
            )

    gross_ex_leases = (
        bs.total_borrowings_reported
        if bs.total_borrowings_reported is not None
        else component_ex_leases
    )

    lease_parts = [v for v in (bs.lease_liabilities_current, bs.lease_liabilities_non_current) if v is not None]
    if gross_ex_leases is None:
        gross_inc_leases = None
    elif lease_parts:
        gross_inc_leases = gross_ex_leases + sum(lease_parts)
    else:
        gross_inc_leases = gross_ex_leases

    if include_leases:
        definition = "GROSS_DEBT_INCLUDING_LEASES"
        selected = gross_inc_leases
    else:
        definition = "GROSS_DEBT_EXCLUDING_LEASES"
        selected = gross_ex_leases

    status = ValidityStatus.OUTLIER_REVIEW if issues else (
        ValidityStatus.VALID if selected is not None else ValidityStatus.MISSING_INPUT
    )
    return gross_ex_leases, gross_inc_leases, selected, definition, status, issues


def resolve_unrestricted_cash(
    bs: BalanceSheetInputs,
) -> tuple[Optional[float], ValidityStatus, list[ValidationIssue]]:
    """Compute eligible unrestricted cash while flagging excess restricted balances (Section 05.2)."""
    if bs.cash_and_cash_equivalents is None:
        return None, ValidityStatus.MISSING_INPUT, []
    other_bank = bs.bank_balances_other_than_cash or 0.0
    restricted = bs.restricted_cash_or_margin_money or 0.0
    unrestricted = bs.cash_and_cash_equivalents + other_bank - restricted
    if restricted > bs.cash_and_cash_equivalents + max(0.0, other_bank):
        return (
            unrestricted,
            ValidityStatus.OUTLIER_REVIEW,
            [
                ValidationIssue(
                    code="RESTRICTED_CASH_EXCEEDS_TOTAL_CASH",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.HIGH,
                    message=(
                        f"restricted_cash_or_margin_money ({restricted:.4f}) exceeds cash + bank "
                        f"balances ({bs.cash_and_cash_equivalents + max(0.0, other_bank):.4f})."
                    ),
                    field_names=[
                        "balance_sheet.cash_and_cash_equivalents",
                        "balance_sheet.restricted_cash_or_margin_money",
                    ],
                    observed_value=unrestricted,
                )
            ],
        )
    return unrestricted, ValidityStatus.VALID, []


def compute_leverage_metrics(
    ctx: NormalizedFinancialContext,
    ebitda_val: Optional[float],
) -> tuple[
    dict[str, FinancialMetricOutput],
    list[ValidationIssue],
    Optional[float],
    Optional[float],
    str,
]:
    """Compute Section 05 debt, net debt, coverage, and provisional leverage flags."""
    metrics: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []
    policy = ctx.request.policy
    bs = ctx.balance

    (
        gross_ex_leases,
        gross_inc_leases,
        selected_debt,
        debt_definition,
        debt_status,
        debt_issues,
    ) = resolve_gross_debt_for_balance_sheet(
        bs,
        include_leases=ctx.request.include_lease_liabilities_in_debt,
        policy=policy,
    )
    issues.extend(debt_issues)

    metrics["gross_debt_excluding_leases"] = _metric(
        "gross_debt_excluding_leases",
        gross_ex_leases,
        "INR_CRORE",
        debt_status if gross_ex_leases is not None else ValidityStatus.MISSING_INPUT,
        issues=debt_issues,
    )
    metrics["gross_debt_including_leases"] = _metric(
        "gross_debt_including_leases",
        gross_inc_leases,
        "INR_CRORE",
        debt_status if gross_inc_leases is not None else ValidityStatus.MISSING_INPUT,
        issues=debt_issues,
    )

    unrestricted_cash, cash_status, cash_issues = resolve_unrestricted_cash(bs)
    issues.extend(cash_issues)

    net_debt: Optional[float] = None
    if selected_debt is not None and unrestricted_cash is not None:
        net_debt = selected_debt - unrestricted_cash
        metrics["net_debt"] = _metric(
            "net_debt",
            net_debt,
            "INR_CRORE",
            cash_status,
            confidence_note="Negative net_debt represents a valid net-cash position.",
            refs=["balance_sheet.cash_and_cash_equivalents"],
        )
        metrics["net_cash_position"] = _metric(
            "net_cash_position",
            1.0 if net_debt < 0.0 else 0.0,
            "BOOL",
            ValidityStatus.VALID,
            label="NET_CASH" if net_debt < 0.0 else "NET_DEBT",
        )
    else:
        metrics["net_debt"] = _metric("net_debt", None, "INR_CRORE", ValidityStatus.MISSING_INPUT)
        metrics["net_cash_position"] = _metric(
            "net_cash_position", None, "BOOL", ValidityStatus.MISSING_INPUT
        )

    # 05.3 Debt-to-equity
    d_to_e = _divide_metric(
        "debt_to_equity",
        selected_debt,
        bs.total_equity,
        unit="RATIO",
        require_positive_denom=True,
        refs=["balance_sheet.total_equity"],
    )
    if d_to_e.value is not None and d_to_e.value > policy.debt_to_equity_elevated:
        flag = ValidationIssue(
            code="DEBT_TO_EQUITY_ELEVATED",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.MEDIUM,
            message=(
                f"debt_to_equity ({d_to_e.value:.2f}x) exceeds provisional band "
                f"{policy.debt_to_equity_elevated:.2f}x."
            ),
            field_names=["balance_sheet.total_equity"],
            observed_value=d_to_e.value,
            threshold=policy.debt_to_equity_elevated,
        )
        issues.append(flag)
        d_to_e.validation_issues.append(flag)
    metrics["debt_to_equity"] = d_to_e

    # 05.4 Debt-to-assets
    d_to_a = _divide_metric(
        "debt_to_assets_pct",
        selected_debt,
        bs.total_assets,
        unit="PCT",
        scale=100.0,
        require_positive_denom=True,
        refs=["balance_sheet.total_assets"],
    )
    if d_to_a.value is not None and d_to_a.value > policy.debt_to_assets_pct_elevated:
        flag = ValidationIssue(
            code="DEBT_TO_ASSETS_ELEVATED",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.MEDIUM,
            message=(
                f"debt_to_assets_pct ({d_to_a.value:.2f}%) exceeds provisional band "
                f"{policy.debt_to_assets_pct_elevated:.2f}%."
            ),
            field_names=["balance_sheet.total_assets"],
            observed_value=d_to_a.value,
            threshold=policy.debt_to_assets_pct_elevated,
        )
        issues.append(flag)
        d_to_a.validation_issues.append(flag)
    metrics["debt_to_assets_pct"] = d_to_a

    # 05.5 Net debt-to-EBITDA (retains negative ratio when net_debt < 0 & ebitda > 0)
    nd_to_ebitda = _divide_metric(
        "net_debt_to_ebitda",
        net_debt,
        ebitda_val,
        unit="RATIO",
        require_positive_denom=True,
        confidence_note=(
            "Negative ratio reflects net-cash position; do not treat as negative leverage risk."
            if net_debt is not None and net_debt < 0.0
            else None
        ),
    )
    if nd_to_ebitda.value is not None and nd_to_ebitda.value > policy.net_debt_to_ebitda_elevated:
        severity = (
            IssueSeverity.HIGH
            if nd_to_ebitda.value > policy.net_debt_to_ebitda_high
            else IssueSeverity.MEDIUM
        )
        flag = ValidationIssue(
            code="NET_DEBT_TO_EBITDA_ELEVATED",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=severity,
            message=(
                f"net_debt_to_ebitda ({nd_to_ebitda.value:.2f}x) exceeds provisional threshold "
                f"{policy.net_debt_to_ebitda_elevated:.2f}x."
            ),
            observed_value=nd_to_ebitda.value,
            threshold=policy.net_debt_to_ebitda_elevated,
        )
        issues.append(flag)
        nd_to_ebitda.validation_issues.append(flag)
    metrics["net_debt_to_ebitda"] = nd_to_ebitda

    # 05.6 Interest coverage
    fin_costs = ctx.income.finance_costs
    if fin_costs is not None and fin_costs < 0.0:
        neg_fin_flag = ValidationIssue(
            code="NEGATIVE_FINANCE_COSTS",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.MEDIUM,
            message=f"finance_costs is negative ({fin_costs}); review accounting before interpreting coverage.",
            field_names=["income_statement.finance_costs"],
            observed_value=fin_costs,
        )
        issues.append(neg_fin_flag)
        ic = _metric(
            "interest_coverage",
            None,
            "RATIO",
            ValidityStatus.OUTLIER_REVIEW,
            refs=["income_statement.ebit", "income_statement.finance_costs"],
            issues=[neg_fin_flag],
        )
    else:
        ic = _divide_metric(
            "interest_coverage",
            ctx.income.ebit,
            fin_costs,
            unit="RATIO",
            require_positive_denom=True,
            refs=["income_statement.ebit", "income_statement.finance_costs"],
        )
        if ic.value is not None and ic.value < policy.interest_coverage_low:
            flag = ValidationIssue(
                code="INTEREST_COVERAGE_PRESSURE",
                status=ValidityStatus.OUTLIER_REVIEW,
                severity=IssueSeverity.HIGH,
                message=(
                    f"interest_coverage ({ic.value:.2f}x) is below provisional threshold "
                    f"{policy.interest_coverage_low:.2f}x."
                ),
                field_names=["income_statement.ebit", "income_statement.finance_costs"],
                observed_value=ic.value,
                threshold=policy.interest_coverage_low,
            )
            issues.append(flag)
            ic.validation_issues.append(flag)
    metrics["interest_coverage"] = ic

    return metrics, issues, selected_debt, unrestricted_cash, debt_definition


def compute_cash_flow_metrics(
    ctx: NormalizedFinancialContext,
    ebitda_val: Optional[float],
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue]]:
    """Compute Section 06 free cash flow, cash conversion, and dividend coverage."""
    metrics: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []

    if ctx.cash_flow is None:
        return metrics, issues

    cf = ctx.cash_flow
    ocf = cf.cash_flow_from_operations
    capex = cf.capital_expenditure

    if ocf is not None and ocf < 0.0:
        issues.append(
            ValidationIssue(
                code="NEGATIVE_OPERATING_CASH_FLOW",
                status=ValidityStatus.OUTLIER_REVIEW,
                severity=IssueSeverity.MEDIUM,
                message=f"Operating cash flow is negative ({ocf:.4f} INR Cr).",
                field_names=["cash_flow.cash_flow_from_operations"],
                observed_value=ocf,
            )
        )

    # 06.1 Free cash flow (never substitute cash_flow_from_investing for capex)
    fcf: Optional[float] = None
    if capex is not None and capex < 0.0:
        capex_err = ValidationIssue(
            code="NEGATIVE_CAPEX_SPEND_INPUT",
            status=ValidityStatus.INVALID_INPUT,
            severity=IssueSeverity.HIGH,
            message="capital_expenditure must be normalized to a non-negative spend amount.",
            field_names=["cash_flow.capital_expenditure"],
            observed_value=capex,
        )
        issues.append(capex_err)
        metrics["free_cash_flow"] = _metric(
            "free_cash_flow",
            None,
            "INR_CRORE",
            ValidityStatus.INVALID_INPUT,
            refs=["cash_flow.cash_flow_from_operations", "cash_flow.capital_expenditure"],
            issues=[capex_err],
        )
    elif ocf is None or capex is None:
        metrics["free_cash_flow"] = _metric(
            "free_cash_flow", None, "INR_CRORE", ValidityStatus.MISSING_INPUT
        )
    else:
        fcf = ocf - capex
        metrics["free_cash_flow"] = _metric(
            "free_cash_flow",
            fcf,
            "INR_CRORE",
            ValidityStatus.VALID,
            refs=["cash_flow.cash_flow_from_operations", "cash_flow.capital_expenditure"],
        )

    # 06.2 OCF / EBITDA
    metrics["operating_cash_flow_to_ebitda"] = _divide_metric(
        "operating_cash_flow_to_ebitda",
        ocf,
        ebitda_val,
        unit="RATIO",
        require_positive_denom=True,
        refs=["cash_flow.cash_flow_from_operations"],
    )

    # 06.3 OCF / PAT
    ocf_pat = _divide_metric(
        "operating_cash_flow_to_pat",
        ocf,
        ctx.income.profit_after_tax,
        unit="RATIO",
        require_positive_denom=True,
        refs=["cash_flow.cash_flow_from_operations", "income_statement.profit_after_tax"],
    )
    if (
        ctx.income.profit_after_tax is not None
        and ctx.income.profit_after_tax > 0.0
        and ocf is not None
        and ocf < 0.0
    ):
        flag = ValidationIssue(
            code="EARNINGS_CASH_CONVERSION_MISMATCH",
            status=ValidityStatus.OUTLIER_REVIEW,
            severity=IssueSeverity.MEDIUM,
            message="Positive PAT alongside negative operating cash flow requires cash-conversion review.",
            field_names=["income_statement.profit_after_tax", "cash_flow.cash_flow_from_operations"],
            observed_value=ocf_pat.value,
        )
        issues.append(flag)
        ocf_pat.validation_issues.append(flag)
    metrics["operating_cash_flow_to_pat"] = ocf_pat

    # 06.4 FCF margin
    op_rev, op_rev_refs, _ = _resolve_operating_revenue(ctx)
    metrics["free_cash_flow_margin_pct"] = _divide_metric(
        "free_cash_flow_margin_pct",
        fcf,
        op_rev,
        unit="PCT",
        scale=100.0,
        refs=["cash_flow.cash_flow_from_operations", "cash_flow.capital_expenditure"] + op_rev_refs,
    )

    # 06.5 Dividend coverage
    div_paid = cf.dividends_paid
    if div_paid is None:
        metrics["dividend_coverage"] = _metric(
            "dividend_coverage", None, "RATIO", ValidityStatus.MISSING_INPUT
        )
    elif div_paid < 0.0:
        div_err = ValidationIssue(
            code="NEGATIVE_DIVIDENDS_PAID_INPUT",
            status=ValidityStatus.INVALID_INPUT,
            severity=IssueSeverity.HIGH,
            message="dividends_paid must be normalized to a non-negative spend amount.",
            field_names=["cash_flow.dividends_paid"],
            observed_value=div_paid,
        )
        issues.append(div_err)
        metrics["dividend_coverage"] = _metric(
            "dividend_coverage",
            None,
            "RATIO",
            ValidityStatus.INVALID_INPUT,
            issues=[div_err],
        )
    elif div_paid == 0.0:
        metrics["dividend_coverage"] = _metric(
            "dividend_coverage",
            None,
            "RATIO",
            ValidityStatus.NOT_APPLICABLE,
            confidence_note="No cash dividend paid during the period.",
            refs=["cash_flow.dividends_paid"],
        )
    else:
        div_cov = _divide_metric(
            "dividend_coverage",
            ocf,
            div_paid,
            unit="RATIO",
            require_positive_denom=True,
            refs=["cash_flow.cash_flow_from_operations", "cash_flow.dividends_paid"],
        )
        if ocf is not None and ocf < 0.0:
            flag = ValidationIssue(
                code="DIVIDEND_CASH_FLOW_STRESS",
                status=ValidityStatus.OUTLIER_REVIEW,
                severity=IssueSeverity.HIGH,
                message="Dividends paid while operating cash flow is negative.",
                field_names=["cash_flow.cash_flow_from_operations", "cash_flow.dividends_paid"],
                observed_value=div_cov.value,
            )
            issues.append(flag)
            div_cov.validation_issues.append(flag)
        metrics["dividend_coverage"] = div_cov

    return metrics, issues


def compute_valuation_metrics(
    ctx: NormalizedFinancialContext,
    selected_debt: Optional[float],
    unrestricted_cash: Optional[float],
    ebitda_val: Optional[float],
    ebitda_status: ValidityStatus = ValidityStatus.VALID,
) -> tuple[dict[str, FinancialMetricOutput], list[ValidationIssue]]:
    """Compute Section 09 valuation ratios when contemporaneous market data is supplied."""
    metrics: dict[str, FinancialMetricOutput] = {}
    issues: list[ValidationIssue] = []
    md = ctx.request.market_data
    if md is None:
        return metrics, issues

    mcap = ctx.normalized_market_cap_cr
    mcap_status = ValidityStatus.VALID

    if md.market_cap_reported is not None and md.market_cap_reported <= 0.0:
        err = ValidationIssue(
            code="NON_POSITIVE_MARKET_CAP",
            status=ValidityStatus.INVALID_INPUT,
            severity=IssueSeverity.HIGH,
            message=f"market_cap_reported must be > 0, got {md.market_cap_reported}.",
            field_names=["market_data.market_cap_reported"],
            observed_value=md.market_cap_reported,
        )
        issues.append(err)
        mcap = None
        mcap_status = ValidityStatus.INVALID_INPUT

    if md.market_price is not None and md.market_price <= 0.0:
        err = ValidationIssue(
            code="NON_POSITIVE_MARKET_PRICE",
            status=ValidityStatus.INVALID_INPUT,
            severity=IssueSeverity.HIGH,
            message=f"market_price must be > 0, got {md.market_price}.",
            field_names=["market_data.market_price"],
            observed_value=md.market_price,
        )
        issues.append(err)
        mcap = None
        mcap_status = ValidityStatus.INVALID_INPUT

    if md.shares_outstanding_basic is not None and md.shares_outstanding_basic <= 0.0:
        err = ValidationIssue(
            code="NON_POSITIVE_SHARES_OUTSTANDING",
            status=ValidityStatus.INVALID_INPUT,
            severity=IssueSeverity.HIGH,
            message=f"shares_outstanding_basic must be > 0, got {md.shares_outstanding_basic}.",
            field_names=["market_data.shares_outstanding_basic"],
            observed_value=md.shares_outstanding_basic,
        )
        issues.append(err)
        mcap = None
        mcap_status = ValidityStatus.INVALID_INPUT

    if (
        mcap is not None
        and md.market_cap_reported is not None
        and md.market_price is not None
        and md.shares_outstanding_basic is not None
        and md.market_price > 0.0
        and md.shares_outstanding_basic > 0.0
    ):
        fx = 1.0 if ctx.request.current_metadata.currency == "INR" else (ctx.request.current_metadata.fx_rate_to_inr or 1.0)
        computed_mcap_cr = md.market_price * md.shares_outstanding_basic * fx * 1e-7
        rel_diff = abs(mcap - computed_mcap_cr) / max(abs(computed_mcap_cr), 1.0)
        if rel_diff > 0.02:
            issues.append(
                ValidationIssue(
                    code="MARKET_CAP_VS_PRICE_SHARES_MISMATCH",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.MEDIUM,
                    message=(
                        f"market_cap_reported ({mcap:.2f} Cr) differs from price*shares "
                        f"({computed_mcap_cr:.2f} Cr) by {rel_diff * 100:.2f}%."
                    ),
                    field_names=[
                        "market_data.market_cap_reported",
                        "market_data.market_price",
                        "market_data.shares_outstanding_basic",
                    ],
                    observed_value=rel_diff,
                    threshold=0.02,
                )
            )
            if mcap_status == ValidityStatus.VALID:
                mcap_status = ValidityStatus.OUTLIER_REVIEW

    if (
        mcap is not None
        and md.market_data_date is not None
        and md.share_count_date is not None
        and md.market_data_date != md.share_count_date
    ):
        issues.append(
            ValidationIssue(
                code="SHARE_COUNT_PRICE_DATE_MISMATCH",
                status=ValidityStatus.LOW_CONFIDENCE,
                severity=IssueSeverity.MEDIUM,
                message=(
                    f"market_data_date ({md.market_data_date}) differs from share_count_date "
                    f"({md.share_count_date})."
                ),
                field_names=["market_data.market_data_date", "market_data.share_count_date"],
            )
        )
        if mcap_status == ValidityStatus.VALID:
            mcap_status = ValidityStatus.LOW_CONFIDENCE

    period_type = ctx.request.current_metadata.period_type
    flow_valuation_note: Optional[str] = None
    flow_valuation_status = mcap_status
    if period_type == PeriodType.QUARTERLY and mcap_status == ValidityStatus.VALID:
        flow_valuation_status = ValidityStatus.LOW_CONFIDENCE
        flow_valuation_note = "Single-quarter flow used for valuation multiple; TTM/annual flow preferred."
        issues.append(
            ValidationIssue(
                code="QUARTERLY_FLOW_USED_IN_VALUATION",
                status=ValidityStatus.LOW_CONFIDENCE,
                severity=IssueSeverity.MEDIUM,
                message="Valuation multiples require TTM or annual earnings/revenue; single-quarter flow yields distorted multiples.",
                field_names=["current_metadata.period_type"],
            )
        )
    elif period_type == PeriodType.POINT_IN_TIME and mcap_status != ValidityStatus.INVALID_INPUT:
        flow_valuation_status = ValidityStatus.PERIOD_MISMATCH
        flow_valuation_note = "POINT_IN_TIME metadata is incompatible with flow-based valuation multiples."

    metrics["market_cap"] = _metric(
        "market_cap",
        mcap,
        "INR_CRORE",
        mcap_status if mcap is not None or mcap_status != ValidityStatus.VALID else ValidityStatus.MISSING_INPUT,
        refs=["market_data.market_price", "market_data.shares_outstanding_basic"],
    )

    if flow_valuation_status == ValidityStatus.PERIOD_MISMATCH:
        metrics["pe_ratio"] = _metric(
            "pe_ratio", None, "RATIO", ValidityStatus.PERIOD_MISMATCH, confidence_note=flow_valuation_note
        )
    else:
        metrics["pe_ratio"] = _divide_metric(
            "pe_ratio",
            mcap,
            ctx.income.profit_attributable_to_parent,
            unit="RATIO",
            require_positive_denom=True,
            status_override=flow_valuation_status,
            confidence_note=flow_valuation_note,
            refs=["market_data", "income_statement.profit_attributable_to_parent"],
        )
    metrics["price_to_book"] = _divide_metric(
        "price_to_book",
        mcap,
        ctx.balance.equity_attributable_to_parent,
        unit="RATIO",
        require_positive_denom=True,
        status_override=mcap_status,
        refs=["market_data", "balance_sheet.equity_attributable_to_parent"],
    )

    ev: Optional[float] = None
    if mcap is not None and selected_debt is not None and unrestricted_cash is not None:
        ev = mcap + selected_debt - unrestricted_cash
        metrics["enterprise_value"] = _metric(
            "enterprise_value",
            ev,
            "INR_CRORE",
            mcap_status,
            refs=["market_data", "balance_sheet.cash_and_cash_equivalents"],
        )
    else:
        metrics["enterprise_value"] = _metric(
            "enterprise_value",
            None,
            "INR_CRORE",
            ValidityStatus.INVALID_INPUT if mcap_status == ValidityStatus.INVALID_INPUT else ValidityStatus.MISSING_INPUT,
        )

    ev_ebitda_status = (
        ValidityStatus.INVALID_INPUT
        if mcap_status == ValidityStatus.INVALID_INPUT
        else (
            ValidityStatus.PERIOD_MISMATCH
            if flow_valuation_status == ValidityStatus.PERIOD_MISMATCH
            else (
                ValidityStatus.OUTLIER_REVIEW
                if ValidityStatus.OUTLIER_REVIEW in (mcap_status, ebitda_status)
                else (
                    ValidityStatus.LOW_CONFIDENCE
                    if ValidityStatus.LOW_CONFIDENCE in (flow_valuation_status, ebitda_status)
                    else ValidityStatus.VALID
                )
            )
        )
    )
    if ev_ebitda_status == ValidityStatus.PERIOD_MISMATCH:
        metrics["ev_to_ebitda"] = _metric(
            "ev_to_ebitda", None, "RATIO", ValidityStatus.PERIOD_MISMATCH, confidence_note=flow_valuation_note
        )
    else:
        metrics["ev_to_ebitda"] = _divide_metric(
            "ev_to_ebitda",
            ev,
            ebitda_val,
            unit="RATIO",
            require_positive_denom=True,
            status_override=ev_ebitda_status,
            confidence_note=flow_valuation_note,
            refs=["market_data", "income_statement.ebit"],
        )

    op_rev, op_rev_refs, _ = _resolve_operating_revenue(ctx)
    if flow_valuation_status == ValidityStatus.PERIOD_MISMATCH:
        metrics["price_to_sales"] = _metric(
            "price_to_sales", None, "RATIO", ValidityStatus.PERIOD_MISMATCH, confidence_note=flow_valuation_note
        )
    else:
        metrics["price_to_sales"] = _divide_metric(
            "price_to_sales",
            mcap,
            op_rev,
            unit="RATIO",
            require_positive_denom=True,
            status_override=flow_valuation_status,
            confidence_note=flow_valuation_note,
            refs=["market_data"] + op_rev_refs,
        )

    if md.dividend_per_share_ttm is None or md.market_price is None:
        metrics["dividend_yield_pct"] = _metric(
            "dividend_yield_pct", None, "PCT", ValidityStatus.MISSING_INPUT
        )
    elif md.dividend_per_share_ttm < 0.0 or md.market_price <= 0.0:
        metrics["dividend_yield_pct"] = _metric(
            "dividend_yield_pct", None, "PCT", ValidityStatus.INVALID_INPUT
        )
    else:
        metrics["dividend_yield_pct"] = _metric(
            "dividend_yield_pct",
            (md.dividend_per_share_ttm / md.market_price) * 100.0,
            "PCT",
            ValidityStatus.VALID,
            refs=["market_data.dividend_per_share_ttm", "market_data.market_price"],
        )

    return metrics, issues
