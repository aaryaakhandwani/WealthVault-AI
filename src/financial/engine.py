"""Orchestration service for WealthVault-AI Finance Engine V1."""

from __future__ import annotations

from src.financial.enums import CompanySectorType, IssueSeverity, ValidityStatus
from src.financial.normalization import normalize_financial_inputs
from src.financial.ratios import (
    compute_cash_flow_metrics,
    compute_leverage_metrics,
    compute_liquidity_metrics,
    compute_profitability_metrics,
    compute_valuation_metrics,
)
from src.financial.schemas import (
    FinancialAnalysisRequest,
    FinancialAnalysisResponse,
    ValidationIssue,
)

_OUT_OF_SCOPE_SECTORS = {
    CompanySectorType.BANK,
    CompanySectorType.NBFC,
    CompanySectorType.INSURANCE,
    CompanySectorType.OTHER_FINANCIAL,
}


def analyze_company_financials(
    request: FinancialAnalysisRequest,
) -> FinancialAnalysisResponse:
    """Validate scope, normalize statements to INR Crore, and compute Finance Engine V1 ratios."""
    debt_definition = (
        "GROSS_DEBT_INCLUDING_LEASES"
        if request.include_lease_liabilities_in_debt
        else "GROSS_DEBT_EXCLUDING_LEASES"
    )

    if request.sector_type in _OUT_OF_SCOPE_SECTORS:
        issue = ValidationIssue(
            code="FINANCIAL_SECTOR_OUT_OF_SCOPE_V1",
            status=ValidityStatus.OUT_OF_SCOPE_V1,
            severity=IssueSeverity.HIGH,
            message=(
                f"Sector type {request.sector_type.value} is OUT_OF_SCOPE_V1; "
                "Finance Engine V1 supports Indian listed non-financial companies only."
            ),
            field_names=["sector_type"],
        )
        return FinancialAnalysisResponse(
            company_id=request.company_id,
            sector_type=request.sector_type,
            accounting_standard=request.accounting_standard,
            scope_status=ValidityStatus.OUT_OF_SCOPE_V1,
            statement_basis=request.current_metadata.statement_basis,
            period_type=request.current_metadata.period_type,
            debt_definition=debt_definition,
            validation_issues=[issue],
        )

    ctx = normalize_financial_inputs(request)
    all_issues = list(ctx.validation_issues)

    if ctx.unit_status == ValidityStatus.UNIT_MISMATCH:
        return FinancialAnalysisResponse(
            company_id=request.company_id,
            sector_type=request.sector_type,
            accounting_standard=request.accounting_standard,
            scope_status=ValidityStatus.UNIT_MISMATCH,
            statement_basis=request.current_metadata.statement_basis,
            period_type=request.current_metadata.period_type,
            debt_definition=debt_definition,
            normalization_records=ctx.normalization_records,
            validation_issues=all_issues,
        )

    profitability, prof_issues, ebitda_val, ebitda_status = compute_profitability_metrics(ctx)
    liquidity, liq_issues = compute_liquidity_metrics(ctx)
    leverage, lev_issues, selected_debt, unrestricted_cash, resolved_debt_def = (
        compute_leverage_metrics(ctx, ebitda_val)
    )
    cash_flow, cf_issues = compute_cash_flow_metrics(ctx, ebitda_val)
    valuation, val_issues = compute_valuation_metrics(
        ctx, selected_debt, unrestricted_cash, ebitda_val, ebitda_status
    )

    all_issues.extend(prof_issues)
    all_issues.extend(liq_issues)
    all_issues.extend(lev_issues)
    all_issues.extend(cf_issues)
    all_issues.extend(val_issues)

    scope_status = ValidityStatus.VALID
    if any(issue.severity == IssueSeverity.HIGH for issue in all_issues):
        scope_status = ValidityStatus.OUTLIER_REVIEW
    elif ctx.unit_status == ValidityStatus.LOW_CONFIDENCE:
        scope_status = ValidityStatus.LOW_CONFIDENCE

    return FinancialAnalysisResponse(
        company_id=request.company_id,
        sector_type=request.sector_type,
        accounting_standard=request.accounting_standard,
        scope_status=scope_status,
        statement_basis=request.current_metadata.statement_basis,
        period_type=request.current_metadata.period_type,
        debt_definition=resolved_debt_def,
        normalization_records=ctx.normalization_records,
        validation_issues=all_issues,
        profitability=profitability,
        liquidity=liquidity,
        leverage=leverage,
        cash_flow=cash_flow,
        valuation=valuation,
    )
