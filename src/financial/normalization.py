"""Monetary unit normalization, basis/period checks, and data-quality validation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from src.financial.enums import IssueSeverity, PeriodType, UnitScale, ValidityStatus
from src.financial.schemas import (
    BalanceSheetInputs,
    CashFlowInputs,
    FinancialAnalysisRequest,
    FinancialPolicyConfig,
    IncomeStatementInputs,
    MonetaryNormalizationRecord,
    StatementPeriodMetadata,
    ValidationIssue,
)

_INR_CRORE_MULTIPLIERS: dict[UnitScale, float] = {
    UnitScale.RUPEES: 1e-7,
    UnitScale.THOUSANDS: 1e-4,
    UnitScale.LAKHS: 1e-2,
    UnitScale.CRORES: 1.0,
}

_NON_MONETARY_MARKET_CAP_RS_TO_CRORE = 1e-7


@dataclass
class NormalizedFinancialContext:
    """Normalized INR-Crore statement bundle with explicit audit & quality logs."""

    request: FinancialAnalysisRequest
    income: IncomeStatementInputs
    balance: BalanceSheetInputs
    cash_flow: Optional[CashFlowInputs]
    prev_income: Optional[IncomeStatementInputs]
    prev_balance: Optional[BalanceSheetInputs]
    prev_cash_flow: Optional[CashFlowInputs]
    unit_status: ValidityStatus
    prev_basis_compatible: bool
    prev_period_compatible: bool
    normalized_market_cap_cr: Optional[float]
    normalized_annual_revenues: Optional[list[tuple[object, Optional[float], bool]]] = None
    normalization_records: list[MonetaryNormalizationRecord] = field(default_factory=list)
    validation_issues: list[ValidationIssue] = field(default_factory=list)


def normalize_monetary_value(
    raw_value: Optional[float],
    *,
    unit_scale: UnitScale,
    currency: str,
    fx_rate_to_inr: Optional[float] = None,
) -> tuple[Optional[float], ValidityStatus, str]:
    """Convert a reported monetary figure into INR Crore without mutating missing values."""
    if raw_value is None:
        return None, ValidityStatus.MISSING_INPUT, "MISSING"

    multiplier = _INR_CRORE_MULTIPLIERS[unit_scale]
    if currency == "INR":
        converted = 0.0 if raw_value == 0.0 else float(raw_value) * multiplier
        return converted, ValidityStatus.VALID, f"INR_{unit_scale.value}_TO_CRORE"

    if fx_rate_to_inr is not None:
        converted = 0.0 if raw_value == 0.0 else float(raw_value) * fx_rate_to_inr * multiplier
        return (
            converted,
            ValidityStatus.LOW_CONFIDENCE,
            f"FX_{currency}_AT_{fx_rate_to_inr}_{unit_scale.value}_TO_CRORE",
        )

    return None, ValidityStatus.UNIT_MISMATCH, f"UNSPECIFIED_FX_RATE_{currency}"


def _normalize_model_fields(
    section_name: str,
    model_obj: object,
    metadata: StatementPeriodMetadata,
    records: list[MonetaryNormalizationRecord],
) -> tuple[dict[str, Optional[float]], ValidityStatus]:
    """Normalize all numeric fields of a statement input Pydantic model to INR Crore."""
    normalized_data: dict[str, Optional[float]] = {}
    worst_status = ValidityStatus.VALID

    for field_name in type(model_obj).model_fields:
        raw_val = getattr(model_obj, field_name)
        norm_val, status, method = normalize_monetary_value(
            raw_val,
            unit_scale=metadata.unit_scale,
            currency=metadata.currency,
            fx_rate_to_inr=metadata.fx_rate_to_inr,
        )
        normalized_data[field_name] = norm_val
        if status == ValidityStatus.UNIT_MISMATCH:
            worst_status = ValidityStatus.UNIT_MISMATCH
        elif status == ValidityStatus.LOW_CONFIDENCE and worst_status == ValidityStatus.VALID:
            worst_status = ValidityStatus.LOW_CONFIDENCE

        if raw_val is not None:
            records.append(
                MonetaryNormalizationRecord(
                    statement_section=section_name,
                    metric_name=field_name,
                    raw_value=raw_val,
                    raw_unit_scale=metadata.unit_scale,
                    raw_currency=metadata.currency,
                    normalized_value_inr_crore=norm_val,
                    normalization_method=method,
                    validity_status=status,
                )
            )
    return normalized_data, worst_status


def _check_previous_compatibility(
    current_meta: StatementPeriodMetadata,
    previous_meta: Optional[StatementPeriodMetadata],
) -> tuple[bool, bool, list[ValidationIssue]]:
    """Enforce Section 00.2 / 02.2 rules preventing basis and period mismatches."""
    if previous_meta is None:
        return True, True, []

    issues: list[ValidationIssue] = []
    basis_ok = True
    period_ok = True

    if previous_meta.statement_basis != current_meta.statement_basis:
        basis_ok = False
        issues.append(
            ValidationIssue(
                code="STATEMENT_BASIS_MISMATCH",
                status=ValidityStatus.BASIS_MISMATCH,
                severity=IssueSeverity.HIGH,
                message=(
                    f"Cannot combine {previous_meta.statement_basis.value} prior period with "
                    f"{current_meta.statement_basis.value} current period."
                ),
                field_names=["previous_metadata.statement_basis", "current_metadata.statement_basis"],
            )
        )

    if (
        previous_meta.period_type != current_meta.period_type
        and not (
            previous_meta.period_type == PeriodType.POINT_IN_TIME
            and current_meta.period_type in (PeriodType.ANNUAL, PeriodType.TTM)
        )
    ):
        period_ok = False
        issues.append(
            ValidationIssue(
                code="PERIOD_TYPE_MISMATCH",
                status=ValidityStatus.PERIOD_MISMATCH,
                severity=IssueSeverity.HIGH,
                message=(
                    f"Incompatible period types: previous={previous_meta.period_type.value}, "
                    f"current={current_meta.period_type.value}."
                ),
                field_names=["previous_metadata.period_type", "current_metadata.period_type"],
            )
        )

    if previous_meta.period_end >= current_meta.period_end:
        period_ok = False
        issues.append(
            ValidationIssue(
                code="NON_CHRONOLOGICAL_PERIOD_END",
                status=ValidityStatus.PERIOD_MISMATCH,
                severity=IssueSeverity.HIGH,
                message=(
                    f"previous_metadata.period_end ({previous_meta.period_end}) must precede "
                    f"current_metadata.period_end ({current_meta.period_end})."
                ),
                field_names=["previous_metadata.period_end", "current_metadata.period_end"],
            )
        )

    return basis_ok, period_ok, issues


def run_data_quality_checks(
    income: IncomeStatementInputs,
    balance: BalanceSheetInputs,
    policy: FinancialPolicyConfig,
    *,
    prefix: str = "",
) -> list[ValidationIssue]:
    """Run Section 02.3 pre-calculation balance-sheet and sign quality checks."""
    issues: list[ValidationIssue] = []
    bs_prefix = f"{prefix}balance_sheet."
    inc_prefix = f"{prefix}income_statement."

    if balance.total_assets is not None and balance.total_assets < 0.0:
        issues.append(
            ValidationIssue(
                code="NEGATIVE_TOTAL_ASSETS",
                status=ValidityStatus.INVALID_INPUT,
                severity=IssueSeverity.HIGH,
                message=f"{bs_prefix}total_assets cannot be negative ({balance.total_assets}).",
                field_names=[f"{bs_prefix}total_assets"],
                observed_value=balance.total_assets,
            )
        )

    for debt_attr in (
        "short_term_borrowings",
        "current_maturities_of_long_term_debt",
        "long_term_borrowings",
        "lease_liabilities_current",
        "lease_liabilities_non_current",
        "total_borrowings_reported",
    ):
        debt_val = getattr(balance, debt_attr)
        if debt_val is not None and debt_val < 0.0:
            issues.append(
                ValidationIssue(
                    code="NEGATIVE_BORROWINGS_COMPONENT",
                    status=ValidityStatus.INVALID_INPUT,
                    severity=IssueSeverity.HIGH,
                    message=f"{bs_prefix}{debt_attr} cannot be negative ({debt_val}).",
                    field_names=[f"{bs_prefix}{debt_attr}"],
                    observed_value=debt_val,
                )
            )

    if balance.total_assets is not None and balance.total_equity_and_liabilities is not None:
        tolerance = max(
            policy.balance_sheet_abs_tolerance_cr,
            policy.balance_sheet_rel_tolerance * max(abs(balance.total_assets), 1.0),
        )
        diff = abs(balance.total_assets - balance.total_equity_and_liabilities)
        if diff > tolerance:
            issues.append(
                ValidationIssue(
                    code="BALANCE_SHEET_IMBALANCE",
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.HIGH,
                    message=(
                        f"{prefix}|total_assets - total_equity_and_liabilities| = {diff:.4f} INR Cr "
                        f"exceeds tolerance {tolerance:.4f} INR Cr."
                    ),
                    field_names=[
                        f"{bs_prefix}total_assets",
                        f"{bs_prefix}total_equity_and_liabilities",
                    ],
                    observed_value=diff,
                    threshold=tolerance,
                )
            )

    for attr, code in (
        ("inventory", "NEGATIVE_INVENTORY"),
        ("trade_receivables", "NEGATIVE_RECEIVABLES"),
        ("cash_and_cash_equivalents", "NEGATIVE_CASH"),
        ("current_assets", "NEGATIVE_CURRENT_ASSETS"),
        ("current_liabilities", "NEGATIVE_CURRENT_LIABILITIES"),
    ):
        val = getattr(balance, attr)
        if val is not None and val < 0.0:
            issues.append(
                ValidationIssue(
                    code=code,
                    status=ValidityStatus.OUTLIER_REVIEW,
                    severity=IssueSeverity.MEDIUM,
                    message=f"{bs_prefix}{attr} is negative ({val} INR Cr); retained unclipped for review.",
                    field_names=[f"{bs_prefix}{attr}"],
                    observed_value=val,
                )
            )

    rev = (
        income.total_operating_revenue
        if income.total_operating_revenue is not None
        else income.revenue_from_operations
    )
    if rev is not None and rev == 0.0:
        issues.append(
            ValidationIssue(
                code="ZERO_REVENUE",
                status=ValidityStatus.NOT_INTERPRETABLE,
                severity=IssueSeverity.MEDIUM,
                message=f"{inc_prefix}operating revenue is zero; revenue-based margins are not interpretable.",
                field_names=[f"{inc_prefix}revenue_from_operations"],
                observed_value=0.0,
            )
        )
    elif rev is not None and rev < 0.0:
        issues.append(
            ValidationIssue(
                code="NEGATIVE_REVENUE",
                status=ValidityStatus.INVALID_INPUT,
                severity=IssueSeverity.HIGH,
                message=f"{inc_prefix}operating revenue is negative ({rev} INR Cr); reject ordinary operating ratios.",
                field_names=[f"{inc_prefix}revenue_from_operations"],
                observed_value=rev,
            )
        )

    return issues


def normalize_financial_inputs(request: FinancialAnalysisRequest) -> NormalizedFinancialContext:
    """Normalize statement inputs to INR Crore and execute compatibility & quality checks."""
    records: list[MonetaryNormalizationRecord] = []
    issues: list[ValidationIssue] = []

    if request.current_metadata.currency != "INR" and request.current_metadata.fx_rate_to_inr is None:
        issues.append(
            ValidationIssue(
                code="MISSING_FX_RATE_POLICY",
                status=ValidityStatus.UNIT_MISMATCH,
                severity=IssueSeverity.HIGH,
                message=(
                    f"Non-INR reporting currency {request.current_metadata.currency!r} requires "
                    "fx_rate_to_inr before INR Crore normalization."
                ),
                field_names=["current_metadata.currency", "current_metadata.fx_rate_to_inr"],
            )
        )
    elif request.current_metadata.currency != "INR":
        issues.append(
            ValidationIssue(
                code="FX_CONVERTED_STATEMENT",
                status=ValidityStatus.LOW_CONFIDENCE,
                severity=IssueSeverity.LOW,
                message=(
                    f"Converted {request.current_metadata.currency} inputs using explicit FX rate "
                    f"{request.current_metadata.fx_rate_to_inr}."
                ),
                field_names=["current_metadata.fx_rate_to_inr"],
            )
        )

    inc_dict, unit_status = _normalize_model_fields(
        "income_statement", request.income_statement, request.current_metadata, records
    )
    bs_dict, bs_unit_status = _normalize_model_fields(
        "balance_sheet", request.balance_sheet, request.current_metadata, records
    )
    if bs_unit_status == ValidityStatus.UNIT_MISMATCH:
        unit_status = ValidityStatus.UNIT_MISMATCH
    elif bs_unit_status == ValidityStatus.LOW_CONFIDENCE and unit_status == ValidityStatus.VALID:
        unit_status = ValidityStatus.LOW_CONFIDENCE

    norm_cf: Optional[CashFlowInputs] = None
    if request.cash_flow is not None:
        cf_dict, cf_unit_status = _normalize_model_fields(
            "cash_flow", request.cash_flow, request.current_metadata, records
        )
        if cf_unit_status == ValidityStatus.UNIT_MISMATCH:
            unit_status = ValidityStatus.UNIT_MISMATCH
        norm_cf = CashFlowInputs(**cf_dict)

    has_previous_data = (
        request.previous_income_statement is not None
        or request.previous_balance_sheet is not None
        or request.previous_cash_flow is not None
    )
    if has_previous_data and request.previous_metadata is None:
        issues.append(
            ValidationIssue(
                code="PREVIOUS_METADATA_ASSUMED_FROM_CURRENT",
                status=ValidityStatus.LOW_CONFIDENCE,
                severity=IssueSeverity.LOW,
                message=(
                    "previous_metadata was not provided; assumed current_metadata unit_scale, "
                    "currency, and statement_basis for prior-period normalization."
                ),
                field_names=["previous_metadata"],
            )
        )

    prev_meta = request.previous_metadata or request.current_metadata
    basis_ok, period_ok, compat_issues = _check_previous_compatibility(
        request.current_metadata, request.previous_metadata
    )
    issues.extend(compat_issues)

    prev_inc: Optional[IncomeStatementInputs] = None
    if request.previous_income_statement is not None:
        prev_inc_dict, prev_inc_unit = _normalize_model_fields(
            "previous_income_statement", request.previous_income_statement, prev_meta, records
        )
        if prev_inc_unit == ValidityStatus.UNIT_MISMATCH:
            unit_status = ValidityStatus.UNIT_MISMATCH
        prev_inc = IncomeStatementInputs(**prev_inc_dict)

    prev_bs: Optional[BalanceSheetInputs] = None
    if request.previous_balance_sheet is not None:
        prev_bs_dict, prev_bs_unit = _normalize_model_fields(
            "previous_balance_sheet", request.previous_balance_sheet, prev_meta, records
        )
        if prev_bs_unit == ValidityStatus.UNIT_MISMATCH:
            unit_status = ValidityStatus.UNIT_MISMATCH
        prev_bs = BalanceSheetInputs(**prev_bs_dict)

    prev_cf: Optional[CashFlowInputs] = None
    if request.previous_cash_flow is not None:
        prev_cf_dict, prev_cf_unit = _normalize_model_fields(
            "previous_cash_flow", request.previous_cash_flow, prev_meta, records
        )
        if prev_cf_unit == ValidityStatus.UNIT_MISMATCH:
            unit_status = ValidityStatus.UNIT_MISMATCH
        prev_cf = CashFlowInputs(**prev_cf_dict)

    norm_annual_revs: Optional[list[tuple[object, Optional[float], bool]]] = None
    if request.historical_annual_revenues is not None:
        norm_annual_revs = []
        for idx, pt in enumerate(request.historical_annual_revenues):
            conv_rev, rev_status, rev_method = normalize_monetary_value(
                pt.revenue,
                unit_scale=request.current_metadata.unit_scale,
                currency=request.current_metadata.currency,
                fx_rate_to_inr=request.current_metadata.fx_rate_to_inr,
            )
            if rev_status == ValidityStatus.UNIT_MISMATCH:
                unit_status = ValidityStatus.UNIT_MISMATCH
            if pt.revenue is not None:
                records.append(
                    MonetaryNormalizationRecord(
                        statement_section="historical_annual_revenues",
                        metric_name=f"revenue[{idx}]",
                        raw_value=pt.revenue,
                        raw_unit_scale=request.current_metadata.unit_scale,
                        raw_currency=request.current_metadata.currency,
                        normalized_value_inr_crore=conv_rev,
                        normalization_method=rev_method,
                        validity_status=rev_status,
                    )
                )
            norm_annual_revs.append((pt.fiscal_year_end, conv_rev, pt.comparability_discontinuity))

    norm_income = IncomeStatementInputs(**inc_dict)
    norm_balance = BalanceSheetInputs(**bs_dict)

    norm_market_cap: Optional[float] = None
    if request.market_data is not None and request.market_data.market_cap_reported is not None:
        norm_market_cap, mcap_status, mcap_method = normalize_monetary_value(
            request.market_data.market_cap_reported,
            unit_scale=request.market_data.market_cap_unit_scale,
            currency=request.current_metadata.currency,
            fx_rate_to_inr=request.current_metadata.fx_rate_to_inr,
        )
        if mcap_status == ValidityStatus.UNIT_MISMATCH:
            unit_status = ValidityStatus.UNIT_MISMATCH
        elif mcap_status == ValidityStatus.LOW_CONFIDENCE and unit_status == ValidityStatus.VALID:
            unit_status = ValidityStatus.LOW_CONFIDENCE
        records.append(
            MonetaryNormalizationRecord(
                statement_section="market_data",
                metric_name="market_cap_reported",
                raw_value=request.market_data.market_cap_reported,
                raw_unit_scale=request.market_data.market_cap_unit_scale,
                raw_currency=request.current_metadata.currency,
                normalized_value_inr_crore=norm_market_cap,
                normalization_method=mcap_method,
                validity_status=mcap_status,
            )
        )
    elif (
        request.market_data is not None
        and request.market_data.market_price is not None
        and request.market_data.shares_outstanding_basic is not None
    ):
        fx = (
            1.0
            if request.current_metadata.currency == "INR"
            else request.current_metadata.fx_rate_to_inr
        )
        if fx is not None:
            raw_mcap = (
                request.market_data.market_price
                * request.market_data.shares_outstanding_basic
                * fx
                * _NON_MONETARY_MARKET_CAP_RS_TO_CRORE
            )
            norm_market_cap = 0.0 if raw_mcap == 0.0 else raw_mcap

    if unit_status != ValidityStatus.UNIT_MISMATCH:
        issues.extend(run_data_quality_checks(norm_income, norm_balance, request.policy))
        if prev_inc is not None or prev_bs is not None:
            issues.extend(
                run_data_quality_checks(
                    prev_inc or IncomeStatementInputs(),
                    prev_bs or BalanceSheetInputs(),
                    request.policy,
                    prefix="previous_",
                )
            )

    return NormalizedFinancialContext(
        request=request,
        income=norm_income,
        balance=norm_balance,
        cash_flow=norm_cf,
        prev_income=prev_inc,
        prev_balance=prev_bs,
        prev_cash_flow=prev_cf,
        unit_status=unit_status,
        prev_basis_compatible=basis_ok,
        prev_period_compatible=period_ok,
        normalized_market_cap_cr=norm_market_cap,
        normalized_annual_revenues=norm_annual_revs,
        normalization_records=records,
        validation_issues=issues,
    )
