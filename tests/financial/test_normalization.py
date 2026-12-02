from datetime import date

import pytest
from pydantic import ValidationError

from src.financial import (
    BalanceSheetInputs,
    CompanySectorType,
    FinancialAnalysisRequest,
    IncomeStatementInputs,
    PeriodType,
    StatementBasis,
    StatementPeriodMetadata,
    UnitScale,
    ValidityStatus,
    analyze_company_financials,
    normalize_monetary_value,
)


def _meta(
    *,
    unit_scale: UnitScale = UnitScale.CRORES,
    currency: str = "INR",
    fx_rate: float | None = None,
    basis: StatementBasis = StatementBasis.CONSOLIDATED,
    period_type: PeriodType = PeriodType.ANNUAL,
    period_start: date = date(2025, 4, 1),
    period_end: date = date(2026, 3, 31),
) -> StatementPeriodMetadata:
    return StatementPeriodMetadata(
        period_start=period_start,
        period_end=period_end,
        period_type=period_type,
        statement_basis=basis,
        currency=currency,
        unit_scale=unit_scale,
        fx_rate_to_inr=fx_rate,
        source_type="ANNUAL_REPORT",
        source_reference="AR-FY26-P42",
    )


def test_monetary_scale_multipliers_and_missing_preservation() -> None:
    assert normalize_monetary_value(10_000_000.0, unit_scale=UnitScale.RUPEES, currency="INR")[0] == pytest.approx(1.0)
    assert normalize_monetary_value(10_000.0, unit_scale=UnitScale.THOUSANDS, currency="INR")[0] == pytest.approx(1.0)
    assert normalize_monetary_value(100.0, unit_scale=UnitScale.LAKHS, currency="INR")[0] == pytest.approx(1.0)
    assert normalize_monetary_value(1.0, unit_scale=UnitScale.CRORES, currency="INR")[0] == pytest.approx(1.0)

    missing_val, missing_status, _ = normalize_monetary_value(None, unit_scale=UnitScale.LAKHS, currency="INR")
    assert missing_val is None
    assert missing_status == ValidityStatus.MISSING_INPUT

    usd_no_fx, usd_status, _ = normalize_monetary_value(10.0, unit_scale=UnitScale.CRORES, currency="USD")
    assert usd_no_fx is None
    assert usd_status == ValidityStatus.UNIT_MISMATCH

    usd_fx, fx_status, _ = normalize_monetary_value(
        2.0, unit_scale=UnitScale.CRORES, currency="USD", fx_rate_to_inr=85.0
    )
    assert usd_fx == pytest.approx(170.0)
    assert fx_status == ValidityStatus.LOW_CONFIDENCE


def test_unit_mismatch_blocks_mixed_currency_evaluation() -> None:
    req = FinancialAnalysisRequest(
        company_id="INFY",
        sector_type=CompanySectorType.NON_FINANCIAL,
        current_metadata=_meta(currency="USD", fx_rate=None),
        income_statement=IncomeStatementInputs(total_operating_revenue=1000.0),
    )
    res = analyze_company_financials(req)
    assert res.scope_status == ValidityStatus.UNIT_MISMATCH
    assert any(i.code == "MISSING_FX_RATE_POLICY" for i in res.validation_issues)
    assert res.profitability == {}


def test_basis_and_period_mismatch_guards() -> None:
    req = FinancialAnalysisRequest(
        company_id="TCS",
        current_metadata=_meta(basis=StatementBasis.CONSOLIDATED),
        previous_metadata=_meta(
            basis=StatementBasis.STANDALONE,
            period_start=date(2024, 4, 1),
            period_end=date(2025, 3, 31),
        ),
        income_statement=IncomeStatementInputs(
            total_operating_revenue=1000.0,
            profit_after_tax=150.0,
            ebit=200.0,
        ),
        previous_income_statement=IncomeStatementInputs(profit_after_tax=120.0),
        balance_sheet=BalanceSheetInputs(total_assets=1000.0, current_liabilities=200.0),
        previous_balance_sheet=BalanceSheetInputs(total_assets=900.0, current_liabilities=180.0),
    )
    res = analyze_company_financials(req)
    assert res.scope_status == ValidityStatus.OUTLIER_REVIEW
    assert any(i.status == ValidityStatus.BASIS_MISMATCH for i in res.validation_issues)
    assert res.profitability["roa_pct"].validity_status == ValidityStatus.BASIS_MISMATCH
    assert res.profitability["profit_growth_pct"].validity_status == ValidityStatus.BASIS_MISMATCH

    bad_period_req = FinancialAnalysisRequest(
        company_id="TCS",
        current_metadata=_meta(period_end=date(2026, 3, 31)),
        previous_metadata=_meta(period_start=date(2025, 4, 1), period_end=date(2026, 3, 31)),
        balance_sheet=BalanceSheetInputs(total_assets=500.0),
        previous_balance_sheet=BalanceSheetInputs(total_assets=450.0),
        income_statement=IncomeStatementInputs(profit_after_tax=50.0),
    )
    bad_period_res = analyze_company_financials(bad_period_req)
    assert bad_period_res.profitability["roa_pct"].validity_status == ValidityStatus.PERIOD_MISMATCH


def test_data_quality_checks_preserve_unclipped_values() -> None:
    req = FinancialAnalysisRequest(
        company_id="TESTCO",
        current_metadata=_meta(),
        income_statement=IncomeStatementInputs(revenue_from_operations=-10.0),
        balance_sheet=BalanceSheetInputs(
            total_assets=100.0,
            total_equity_and_liabilities=110.0,
            inventory=-5.0,
            current_assets=30.0,
            current_liabilities=20.0,
        ),
    )
    res = analyze_company_financials(req)
    codes = {issue.code for issue in res.validation_issues}
    assert "BALANCE_SHEET_IMBALANCE" in codes
    assert "NEGATIVE_INVENTORY" in codes
    assert "NEGATIVE_REVENUE" in codes
    # Quick ratio uses unclipped negative inventory (30 - (-5)) / 20 = 1.75 rather than clamping to 0
    assert res.liquidity["quick_ratio"].value == pytest.approx(1.75)


def test_negative_borrowings_and_previous_quality_checks() -> None:
    req = FinancialAnalysisRequest(
        company_id="DEBTCHECK",
        current_metadata=_meta(),
        previous_metadata=_meta(period_start=date(2024, 4, 1), period_end=date(2025, 3, 31)),
        income_statement=IncomeStatementInputs(total_operating_revenue=200.0),
        balance_sheet=BalanceSheetInputs(
            total_assets=100.0,
            current_assets=50.0,
            short_term_borrowings=-5.0,
            current_liabilities=-10.0,
        ),
        previous_balance_sheet=BalanceSheetInputs(total_assets=-1.0),
    )
    res = analyze_company_financials(req)
    codes = {issue.code for issue in res.validation_issues}
    assert "NEGATIVE_BORROWINGS_COMPONENT" in codes
    assert "NEGATIVE_TOTAL_ASSETS" in codes
    assert res.liquidity["current_ratio"].validity_status == ValidityStatus.NOT_INTERPRETABLE


def test_strict_schema_validation_rejects_booleans_and_nan() -> None:
    with pytest.raises(ValidationError):
        IncomeStatementInputs(revenue_from_operations=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        IncomeStatementInputs(revenue_from_operations=float("nan"))
    with pytest.raises(ValidationError):
        _meta(period_start=date(2026, 4, 1), period_end=date(2026, 3, 31))
