from datetime import date

import pytest
from fastapi.testclient import TestClient

from src.financial import (
    AnnualRevenuePoint,
    BalanceSheetInputs,
    CashFlowInputs,
    FinancialAnalysisRequest,
    FinancialPolicyConfig,
    IncomeStatementInputs,
    PeriodType,
    StatementBasis,
    StatementPeriodMetadata,
    UnitScale,
    ValidityStatus,
    analyze_company_financials,
)
from src.main import app

client = TestClient(app)


def _annual_meta(start: date, end: date, *, basis: StatementBasis = StatementBasis.CONSOLIDATED) -> StatementPeriodMetadata:
    return StatementPeriodMetadata(
        period_start=start,
        period_end=end,
        period_type=PeriodType.ANNUAL,
        statement_basis=basis,
        currency="INR",
        unit_scale=UnitScale.CRORES,
        source_type="ANNUAL_REPORT",
        source_reference=f"AR-{end.year}",
    )


def test_roic_and_exact_credit_efficiency_cycle() -> None:
    req = FinancialAnalysisRequest(
        company_id="MFGCO",
        current_metadata=_annual_meta(date(2025, 4, 1), date(2026, 3, 31)),  # 365 days
        previous_metadata=_annual_meta(date(2024, 4, 1), date(2025, 3, 31)),
        income_statement=IncomeStatementInputs(
            revenue_from_operations=1_000.0,
            total_operating_revenue=1_000.0,
            cost_of_goods_sold=600.0,
            credit_sales=800.0,
            credit_purchases=500.0,
            ebit=200.0,
            profit_before_tax=180.0,
            income_tax_expense=45.0,  # ETR = 25% -> NOPAT = 150
            profit_after_tax=135.0,
        ),
        previous_income_statement=IncomeStatementInputs(
            total_operating_revenue=800.0,
            cost_of_goods_sold=480.0,
            credit_sales=640.0,
            credit_purchases=400.0,
            profit_after_tax=100.0,
        ),
        balance_sheet=BalanceSheetInputs(
            total_assets=1_100.0,
            inventory=90.0,
            trade_receivables=100.0,
            trade_payables=70.0,
            cash_and_cash_equivalents=100.0,
            total_borrowings_reported=200.0,
            total_equity=600.0,  # IC = 200 + 600 - 100 = 700
        ),
        previous_balance_sheet=BalanceSheetInputs(
            total_assets=900.0,   # avg assets = 1000
            inventory=70.0,       # avg inv = 80
            trade_receivables=60.0,  # avg rec = 80
            trade_payables=50.0,     # avg pay = 60
            cash_and_cash_equivalents=100.0,
            total_borrowings_reported=100.0,
            total_equity=500.0,  # prev IC = 500 -> avg IC = 600
        ),
    )
    res = analyze_company_financials(req)
    assert res.profitability["effective_tax_rate"].value == pytest.approx(0.25)
    assert res.profitability["nopat"].value == pytest.approx(150.0)
    assert res.profitability["roic_pct"].value == pytest.approx(25.0)
    assert res.profitability["roic_pct"].validity_status == ValidityStatus.VALID

    # Efficiency exact calendar days = 365
    assert res.efficiency["asset_turnover"].value == pytest.approx(1.0)
    assert res.efficiency["inventory_turnover"].value == pytest.approx(600.0 / 80.0)
    assert res.efficiency["inventory_days"].value == pytest.approx(80.0 / 600.0 * 365.0)
    assert res.efficiency["receivables_days"].value == pytest.approx(80.0 / 800.0 * 365.0)
    assert res.efficiency["payables_days"].value == pytest.approx(60.0 / 500.0 * 365.0)
    expected_ccc = (80.0 / 600.0 + 80.0 / 800.0 - 60.0 / 500.0) * 365.0
    assert res.efficiency["cash_conversion_cycle_days"].value == pytest.approx(expected_ccc)
    assert res.growth["revenue_growth_yoy_pct"].value == pytest.approx(25.0)


def test_proxy_efficiency_labels_and_roic_normalized_tax_fallback() -> None:
    req = FinancialAnalysisRequest(
        company_id="PROXYCO",
        current_metadata=_annual_meta(date(2025, 4, 1), date(2026, 3, 31)),
        income_statement=IncomeStatementInputs(
            total_operating_revenue=365.0,
            cost_of_goods_sold=365.0,
            ebit=50.0,
            profit_before_tax=50.0,
            income_tax_expense=-5.0,  # Negative exceptional tax -> use approved normalized_tax_rate
        ),
        balance_sheet=BalanceSheetInputs(
            total_assets=500.0,
            inventory=0.0,  # Zero inventory -> inventory_turnover NOT_INTERPRETABLE, CCC MISSING_INPUT
            trade_receivables=30.0,
            trade_payables=20.0,
            cash_and_cash_equivalents=50.0,
            total_borrowings_reported=100.0,
            total_equity=200.0,  # IC = 250
        ),
        policy=FinancialPolicyConfig(normalized_tax_rate=0.25),
    )
    res = analyze_company_financials(req)
    assert res.profitability["effective_tax_rate"].validity_status == ValidityStatus.OUTLIER_REVIEW
    assert res.profitability["nopat"].value == pytest.approx(37.5)
    assert res.profitability["roic_pct"].value == pytest.approx(15.0)
    assert res.profitability["roic_pct"].validity_status == ValidityStatus.LOW_CONFIDENCE

    assert "receivables_days_revenue_proxy" in res.efficiency
    assert res.efficiency["receivables_days_revenue_proxy"].value == pytest.approx(30.0)
    assert "payables_days_cogs_proxy" in res.efficiency
    assert res.efficiency["payables_days_cogs_proxy"].value == pytest.approx(20.0)
    assert res.efficiency["inventory_turnover"].validity_status == ValidityStatus.NOT_INTERPRETABLE
    assert res.efficiency["cash_conversion_cycle_days"].validity_status == ValidityStatus.LOW_CONFIDENCE
    assert res.efficiency["cash_conversion_cycle_days"].value == pytest.approx(10.0)


def test_cash_flow_warnings_and_growth_quality_flags() -> None:
    req = FinancialAnalysisRequest(
        company_id="STRESSCO",
        current_metadata=_annual_meta(date(2025, 4, 1), date(2026, 3, 31)),
        previous_metadata=_annual_meta(date(2024, 4, 1), date(2025, 3, 31)),
        income_statement=IncomeStatementInputs(
            total_operating_revenue=120.0,  # +20% revenue growth
            cost_of_goods_sold=80.0,
            ebit=5.0,
            finance_costs=10.0,             # IC = 0.5 < 2.0
            profit_after_tax=4.0,           # Down from 10.0 (- margin compressed 10% -> 3.33%)
        ),
        previous_income_statement=IncomeStatementInputs(
            total_operating_revenue=100.0,
            cost_of_goods_sold=60.0,
            profit_after_tax=10.0,
        ),
        balance_sheet=BalanceSheetInputs(
            total_assets=300.0,
            inventory=20.0,
            trade_receivables=50.0,  # Rec days worsened steeply
            trade_payables=10.0,
            total_borrowings_reported=200.0,  # Debt +100% vs rev +20%
        ),
        previous_balance_sheet=BalanceSheetInputs(
            total_assets=200.0,
            inventory=15.0,
            trade_receivables=10.0,
            trade_payables=10.0,
            total_borrowings_reported=100.0,
        ),
        cash_flow=CashFlowInputs(
            cash_flow_from_operations=-10.0,
            capital_expenditure=5.0,
        ),
        previous_cash_flow=CashFlowInputs(
            cash_flow_from_operations=-2.0,
            capital_expenditure=3.0,
        ),
    )
    res = analyze_company_financials(req)
    codes = {i.code for i in res.validation_issues}
    assert "PERSISTENT_NEGATIVE_OPERATING_CASH_FLOW" in codes
    assert "EARNINGS_CASH_CONVERSION_STRESS" in codes
    assert "PERSISTENT_NEGATIVE_FCF" in codes
    assert "CASH_FLOW_AND_DEBT_STRESS" in codes
    assert "REVENUE_UP_PAT_DOWN" in codes
    assert "REVENUE_UP_OCF_DOWN" in codes
    assert "MARGIN_COMPRESSION" in codes
    assert "GROWTH_WITH_RISING_RECEIVABLES" in codes
    assert "GROWTH_WITH_RISING_DEBT" in codes


def test_multi_year_revenue_consistency_cagr_and_endpoint() -> None:
    payload = {
        "company_id": "COMPOUND",
        "current_metadata": {
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "period_type": "ANNUAL",
            "statement_basis": "CONSOLIDATED",
            "currency": "INR",
            "unit_scale": "CRORES",
            "source_type": "ANNUAL_REPORT",
            "source_reference": "AR-FY26",
        },
        "historical_annual_revenues": [
            {"fiscal_year_end": "2022-03-31", "revenue": 100.0},
            {"fiscal_year_end": "2023-03-31", "revenue": 110.0},
            {"fiscal_year_end": "2024-03-31", "revenue": 121.0},
            {"fiscal_year_end": "2025-03-31", "revenue": 133.1},
            {"fiscal_year_end": "2026-03-31", "revenue": 120.0},
            {"fiscal_year_end": "2027-03-31", "revenue": 110.0},
        ],
    }
    response = client.post("/api/v1/financial/analyze", json=payload)
    assert response.status_code == 200
    body = response.json()
    rc = body["revenue_consistency"]
    assert rc is not None
    assert rc["revenue_cagr_3y_pct"] == pytest.approx((((110.0 / 121.0) ** (1.0 / 3.0)) - 1.0) * 100.0)
    assert rc["revenue_cagr_5y_pct"] == pytest.approx((((110.0 / 100.0) ** (1.0 / 5.0)) - 1.0) * 100.0)
    assert rc["revenue_positive_growth_years"] == 3
    assert rc["revenue_negative_growth_years"] == 2
    assert rc["revenue_series_completeness_pct"] == pytest.approx(100.0)
    assert any(i["code"] == "REVENUE_DECLINE_REPEAT" for i in body["validation_issues"])


def test_missing_annual_point_and_revenue_growth_edge_cases() -> None:
    req = FinancialAnalysisRequest(
        company_id="GAPCO",
        current_metadata=_annual_meta(date(2025, 4, 1), date(2026, 3, 31)),
        previous_metadata=_annual_meta(date(2024, 4, 1), date(2025, 3, 31)),
        income_statement=IncomeStatementInputs(total_operating_revenue=50.0),
        previous_income_statement=IncomeStatementInputs(total_operating_revenue=0.0),
        historical_annual_revenues=[
            AnnualRevenuePoint(fiscal_year_end=date(2023, 3, 31), revenue=100.0),
            AnnualRevenuePoint(fiscal_year_end=date(2024, 3, 31), revenue=None),
            AnnualRevenuePoint(fiscal_year_end=date(2025, 3, 31), revenue=120.0),
            AnnualRevenuePoint(fiscal_year_end=date(2026, 3, 31), revenue=140.0),
        ],
    )
    res = analyze_company_financials(req)
    assert res.growth["revenue_growth_yoy_pct"].validity_status == ValidityStatus.NOT_INTERPRETABLE
    assert res.revenue_consistency is not None
    assert res.revenue_consistency.revenue_cagr_3y_pct is None
    assert res.revenue_consistency.revenue_series_completeness_pct == pytest.approx(75.0)
