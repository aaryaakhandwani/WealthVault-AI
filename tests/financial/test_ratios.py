from datetime import date

import pytest

from src.financial import (
    BalanceSheetInputs,
    CashFlowInputs,
    CompanySectorType,
    FinancialAnalysisRequest,
    IncomeStatementInputs,
    MarketDataInputs,
    PeriodType,
    ProfitabilityTrendLabel,
    StatementBasis,
    StatementPeriodMetadata,
    UnitScale,
    ValidityStatus,
    analyze_company_financials,
)


def _meta(
    *,
    unit_scale: UnitScale = UnitScale.LAKHS,
    period_start: date = date(2025, 4, 1),
    period_end: date = date(2026, 3, 31),
) -> StatementPeriodMetadata:
    return StatementPeriodMetadata(
        period_start=period_start,
        period_end=period_end,
        period_type=PeriodType.ANNUAL,
        statement_basis=StatementBasis.CONSOLIDATED,
        currency="INR",
        unit_scale=unit_scale,
        source_type="EXCHANGE_FILING",
        source_reference="NSE-2026-Q4",
    )


def test_out_of_scope_financial_institution_returns_explicit_status() -> None:
    for sector in (
        CompanySectorType.BANK,
        CompanySectorType.NBFC,
        CompanySectorType.INSURANCE,
    ):
        req = FinancialAnalysisRequest(
            company_id="HDFCBANK",
            sector_type=sector,
            current_metadata=_meta(),
        )
        res = analyze_company_financials(req)
        assert res.scope_status == ValidityStatus.OUT_OF_SCOPE_V1
        assert res.validation_issues[0].code == "FINANCIAL_SECTOR_OUT_OF_SCOPE_V1"


def test_full_company_analysis_normalized_from_lakhs() -> None:
    # Figures in INR Lakhs -> normalized by 0.01 to INR Crore
    req = FinancialAnalysisRequest(
        company_id="ACME_IND",
        current_metadata=_meta(unit_scale=UnitScale.LAKHS),
        previous_metadata=_meta(
            unit_scale=UnitScale.LAKHS,
            period_start=date(2024, 4, 1),
            period_end=date(2025, 3, 31),
        ),
        income_statement=IncomeStatementInputs(
            revenue_from_operations=100_000.0,  # 1000 Cr
            total_operating_revenue=100_000.0,
            cost_of_goods_sold=60_000.0,        # 600 Cr
            ebit=20_000.0,                      # 200 Cr
            depreciation_amortisation=5_000.0,  # 50 Cr -> EBITDA = 250 Cr
            reported_ebitda=25_000.0,
            finance_costs=2_000.0,              # 20 Cr -> IC = 10x
            profit_after_tax=14_000.0,          # 140 Cr
            profit_attributable_to_parent=13_500.0,  # 135 Cr
        ),
        previous_income_statement=IncomeStatementInputs(profit_after_tax=10_000.0),  # 100 Cr -> +40%
        balance_sheet=BalanceSheetInputs(
            total_assets=120_000.0,                 # 1200 Cr
            total_equity_and_liabilities=120_000.0,
            current_assets=45_000.0,                # 450 Cr
            inventory=15_000.0,                     # 150 Cr
            cash_and_cash_equivalents=10_000.0,     # 100 Cr
            restricted_cash_or_margin_money=2_000.0, # 20 Cr -> unrestricted = 80 Cr
            current_liabilities=30_000.0,           # 300 Cr
            short_term_borrowings=5_000.0,          # 50 Cr
            long_term_borrowings=15_000.0,          # 150 Cr -> ex leases = 200 Cr
            lease_liabilities_non_current=5_000.0,  # 50 Cr -> inc leases = 250 Cr
            total_equity=60_000.0,                  # 600 Cr
            equity_attributable_to_parent=58_000.0, # 580 Cr
        ),
        previous_balance_sheet=BalanceSheetInputs(
            total_assets=100_000.0,                 # avg assets = 1100 Cr
            current_liabilities=20_000.0,           # avg CE = (900 + 800)/2 = 850 Cr
            total_equity=50_000.0,                  # avg eq = 550 Cr
            equity_attributable_to_parent=50_000.0, # avg parent eq = 540 Cr
        ),
        cash_flow=CashFlowInputs(
            cash_flow_from_operations=22_000.0,  # 220 Cr
            capital_expenditure=7_000.0,         # 70 Cr -> FCF = 150 Cr
            dividends_paid=4_000.0,              # 40 Cr -> Div Cov = 5.5x
        ),
        market_data=MarketDataInputs(
            market_cap_reported=3_000.0,         # 3000 Cr
            market_cap_unit_scale=UnitScale.CRORES,
            market_price=300.0,
            dividend_per_share_ttm=4.5,
        ),
    )
    res = analyze_company_financials(req)
    assert res.scope_status == ValidityStatus.VALID

    # Profitability
    assert res.profitability["gross_profit"].value == pytest.approx(400.0)
    assert res.profitability["gross_margin_pct"].value == pytest.approx(40.0)
    assert res.profitability["ebitda"].value == pytest.approx(250.0)
    assert res.profitability["ebitda_margin_pct"].value == pytest.approx(25.0)
    assert res.profitability["roa_pct"].value == pytest.approx(140.0 / 1100.0 * 100.0)
    assert res.profitability["roe_parent_pct"].value == pytest.approx(135.0 / 540.0 * 100.0)
    assert res.profitability["roce_pct"].value == pytest.approx(200.0 / 850.0 * 100.0)
    assert res.profitability["profit_growth_pct"].value == pytest.approx(40.0)
    assert res.profitability["profit_growth_pct"].label == ProfitabilityTrendLabel.GROWTH.value

    # Liquidity
    assert res.liquidity["current_ratio"].value == pytest.approx(1.5)
    assert res.liquidity["quick_ratio"].value == pytest.approx(1.0)
    assert res.liquidity["cash_ratio"].value == pytest.approx(100.0 / 300.0)
    assert res.liquidity["net_working_capital"].value == pytest.approx(150.0)

    # Leverage (inc leases = 250, unrestricted cash = 80 -> net_debt = 170)
    assert res.leverage["gross_debt_excluding_leases"].value == pytest.approx(200.0)
    assert res.leverage["gross_debt_including_leases"].value == pytest.approx(250.0)
    assert res.leverage["net_debt"].value == pytest.approx(170.0)
    assert res.leverage["net_cash_position"].value == 0.0
    assert res.leverage["net_debt_to_ebitda"].value == pytest.approx(170.0 / 250.0)
    assert res.leverage["interest_coverage"].value == pytest.approx(10.0)

    # Cash flow
    assert res.cash_flow["free_cash_flow"].value == pytest.approx(150.0)
    assert res.cash_flow["dividend_coverage"].value == pytest.approx(5.5)

    # Valuation (EV = 3000 + 250 - 80 = 3170)
    assert res.valuation["enterprise_value"].value == pytest.approx(3170.0)
    assert res.valuation["ev_to_ebitda"].value == pytest.approx(3170.0 / 250.0)
    assert res.valuation["dividend_yield_pct"].value == pytest.approx(1.5)


def test_missing_inputs_never_silently_zeroed_and_negative_preserved() -> None:
    req = FinancialAnalysisRequest(
        company_id="LOSSCO",
        current_metadata=_meta(unit_scale=UnitScale.CRORES),
        previous_metadata=_meta(
            unit_scale=UnitScale.CRORES,
            period_start=date(2024, 4, 1),
            period_end=date(2025, 3, 31),
        ),
        income_statement=IncomeStatementInputs(
            revenue_from_operations=500.0,
            cost_of_goods_sold=None,  # Not disclosed -> NOT_APPLICABLE
            ebit=-20.0,
            depreciation_amortisation=10.0,
            reported_ebitda=50.0,    # Disagrees with -10 derived -> OUTLIER_REVIEW
            profit_after_tax=15.0,
            profit_attributable_to_parent=15.0,
        ),
        previous_income_statement=IncomeStatementInputs(profit_after_tax=-30.0),
        balance_sheet=BalanceSheetInputs(
            total_assets=400.0,
            current_assets=100.0,
            inventory=None,           # Missing -> quick_ratio MISSING_INPUT
            current_liabilities=80.0,
            cash_and_cash_equivalents=90.0,
            total_borrowings_reported=20.0,
            total_equity=200.0,       # Positive total_equity -> roe_total_equity_pct valid
            equity_attributable_to_parent=-10.0,  # Negative equity -> ROE NOT_INTERPRETABLE
        ),
        cash_flow=CashFlowInputs(
            cash_flow_from_operations=-12.0,
            capital_expenditure=None,
            cash_flow_from_investing=-30.0,  # Must NEVER be substituted for capex
            dividends_paid=5.0,
        ),
    )
    res = analyze_company_financials(req)
    assert res.profitability["gross_margin_pct"].validity_status == ValidityStatus.NOT_APPLICABLE
    assert res.profitability["ebitda"].validity_status == ValidityStatus.OUTLIER_REVIEW
    assert res.profitability["ebit_margin_pct"].value == pytest.approx(-4.0)
    assert res.profitability["roe_parent_pct"].validity_status == ValidityStatus.NOT_INTERPRETABLE
    assert res.profitability["roe_total_equity_pct"].value == pytest.approx(7.5)
    assert res.profitability["profit_growth_pct"].label == ProfitabilityTrendLabel.LOSS_TO_PROFIT.value

    assert res.liquidity["quick_ratio"].validity_status == ValidityStatus.MISSING_INPUT
    assert res.leverage["net_debt"].value == pytest.approx(-70.0)
    assert res.leverage["net_cash_position"].value == 1.0
    assert res.leverage["net_debt_to_ebitda"].validity_status == ValidityStatus.NOT_INTERPRETABLE

    assert res.cash_flow["free_cash_flow"].validity_status == ValidityStatus.MISSING_INPUT
    codes = {i.code for i in res.validation_issues}
    assert "EBITDA_REPORTED_VS_DERIVED_DISAGREEMENT" in codes
    assert "DIVIDEND_CASH_FLOW_STRESS" in codes
    assert "EARNINGS_CASH_CONVERSION_MISMATCH" in codes


def test_zero_dividend_and_date_mismatch_valuation_rules() -> None:
    req = FinancialAnalysisRequest(
        company_id="GROWTHCO",
        current_metadata=_meta(unit_scale=UnitScale.CRORES),
        income_statement=IncomeStatementInputs(
            total_operating_revenue=200.0,
            ebit=30.0,
            finance_costs=0.0,
            profit_attributable_to_parent=20.0,
        ),
        balance_sheet=BalanceSheetInputs(
            total_assets=250.0,
            cash_and_cash_equivalents=40.0,
            total_borrowings_reported=10.0,
            equity_attributable_to_parent=100.0,
        ),
        cash_flow=CashFlowInputs(
            cash_flow_from_operations=25.0,
            capital_expenditure=-5.0,  # Invalid negative spend sign
            dividends_paid=0.0,        # Zero dividend -> NOT_APPLICABLE
        ),
        market_data=MarketDataInputs(
            market_price=200.0,
            market_data_date=date(2026, 6, 1),
            shares_outstanding_basic=10_000_000.0,  # MCap = 200 Cr
            share_count_date=date(2026, 3, 31),
        ),
    )
    res = analyze_company_financials(req)
    assert res.leverage["interest_coverage"].validity_status == ValidityStatus.NOT_INTERPRETABLE
    assert res.cash_flow["free_cash_flow"].validity_status == ValidityStatus.INVALID_INPUT
    assert res.cash_flow["dividend_coverage"].validity_status == ValidityStatus.NOT_APPLICABLE
    assert res.valuation["market_cap"].value == pytest.approx(200.0)
    assert res.valuation["market_cap"].validity_status == ValidityStatus.LOW_CONFIDENCE
    assert any(i.code == "SHARE_COUNT_PRICE_DATE_MISMATCH" for i in res.validation_issues)


def test_restricted_cash_exceeds_cash_and_inferred_previous_metadata_flags() -> None:
    req = FinancialAnalysisRequest(
        company_id="FLAGCO",
        current_metadata=_meta(unit_scale=UnitScale.CRORES),
        income_statement=IncomeStatementInputs(
            total_operating_revenue=100.0,
            profit_after_tax=10.0,
        ),
        balance_sheet=BalanceSheetInputs(
            total_assets=100.0,
            cash_and_cash_equivalents=5.0,
            restricted_cash_or_margin_money=10.0,
            total_borrowings_reported=20.0,
        ),
        previous_balance_sheet=BalanceSheetInputs(total_assets=90.0),
    )
    res = analyze_company_financials(req)
    codes = {issue.code for issue in res.validation_issues}
    assert "RESTRICTED_CASH_EXCEEDS_TOTAL_CASH" in codes
    assert "PREVIOUS_METADATA_ASSUMED_FROM_CURRENT" in codes
    assert res.leverage["net_debt"].validity_status == ValidityStatus.OUTLIER_REVIEW


def test_market_cap_cross_check_non_positive_cap_and_quarterly_valuation_guard() -> None:
    # 1. Negative reported market cap -> INVALID_INPUT
    bad_cap_req = FinancialAnalysisRequest(
        company_id="BADCAP",
        current_metadata=_meta(unit_scale=UnitScale.CRORES),
        income_statement=IncomeStatementInputs(profit_attributable_to_parent=10.0),
        market_data=MarketDataInputs(market_cap_reported=-100.0),
    )
    bad_cap_res = analyze_company_financials(bad_cap_req)
    assert bad_cap_res.valuation["market_cap"].validity_status == ValidityStatus.INVALID_INPUT
    assert any(i.code == "NON_POSITIVE_MARKET_CAP" for i in bad_cap_res.validation_issues)

    # 2. Reported mcap vs price*shares mismatch + QUARTERLY period warning
    q_meta = StatementPeriodMetadata(
        period_start=date(2026, 1, 1),
        period_end=date(2026, 3, 31),
        period_type=PeriodType.QUARTERLY,
        statement_basis=StatementBasis.CONSOLIDATED,
        currency="INR",
        unit_scale=UnitScale.CRORES,
        source_type="EXCHANGE_FILING",
        source_reference="Q4-FY26",
    )
    mismatch_req = FinancialAnalysisRequest(
        company_id="MISMATCH",
        current_metadata=q_meta,
        income_statement=IncomeStatementInputs(
            total_operating_revenue=100.0,
            profit_attributable_to_parent=10.0,
        ),
        market_data=MarketDataInputs(
            market_cap_reported=500.0,
            market_price=200.0,
            shares_outstanding_basic=10_000_000.0,  # 200 Cr vs 500 Cr reported
        ),
    )
    mismatch_res = analyze_company_financials(mismatch_req)
    codes = {i.code for i in mismatch_res.validation_issues}
    assert "MARKET_CAP_VS_PRICE_SHARES_MISMATCH" in codes
    assert mismatch_res.valuation["market_cap"].validity_status == ValidityStatus.OUTLIER_REVIEW

    # 3. Clean QUARTERLY flow valuation gets LOW_CONFIDENCE warning
    q_req = FinancialAnalysisRequest(
        company_id="QCO",
        current_metadata=q_meta,
        income_statement=IncomeStatementInputs(
            total_operating_revenue=100.0,
            profit_attributable_to_parent=10.0,
        ),
        market_data=MarketDataInputs(market_cap_reported=500.0),
    )
    q_res = analyze_company_financials(q_req)
    assert any(i.code == "QUARTERLY_FLOW_USED_IN_VALUATION" for i in q_res.validation_issues)
    assert q_res.valuation["pe_ratio"].validity_status == ValidityStatus.LOW_CONFIDENCE
