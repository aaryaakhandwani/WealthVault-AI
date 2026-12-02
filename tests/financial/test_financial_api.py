from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_financial_analyze_endpoint_happy_path() -> None:
    payload = {
        "company_id": "TCS",
        "sector_type": "NON_FINANCIAL",
        "current_metadata": {
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "period_type": "ANNUAL",
            "statement_basis": "CONSOLIDATED",
            "currency": "INR",
            "unit_scale": "CRORES",
            "source_type": "ANNUAL_REPORT",
            "source_reference": "TCS-AR-2026",
        },
        "income_statement": {
            "revenue_from_operations": 250000.0,
            "total_operating_revenue": 250000.0,
            "ebit": 60000.0,
            "depreciation_amortisation": 5000.0,
            "finance_costs": 800.0,
            "profit_after_tax": 45000.0,
            "profit_attributable_to_parent": 44800.0,
        },
        "balance_sheet": {
            "total_assets": 150000.0,
            "total_equity_and_liabilities": 150000.0,
            "current_assets": 110000.0,
            "inventory": 0.0,
            "cash_and_cash_equivalents": 40000.0,
            "current_liabilities": 45000.0,
            "total_borrowings_reported": 8000.0,
            "total_equity": 95000.0,
            "equity_attributable_to_parent": 94500.0,
        },
    }
    response = client.post("/api/v1/financial/analyze", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["company_id"] == "TCS"
    assert body["scope_status"] == "VALID"
    assert body["profitability"]["ebitda"]["value"] == 65000.0
    assert body["leverage"]["net_cash_position"]["value"] == 1.0


def test_financial_analyze_endpoint_out_of_scope_bank() -> None:
    payload = {
        "company_id": "ICICIBANK",
        "sector_type": "BANK",
        "current_metadata": {
            "period_end": "2026-03-31",
            "period_type": "ANNUAL",
            "statement_basis": "CONSOLIDATED",
            "source_type": "FILING",
            "source_reference": "ICICI-FY26",
        },
    }
    response = client.post("/api/v1/financial/analyze", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["scope_status"] == "OUT_OF_SCOPE_V1"


def test_financial_analyze_endpoint_rejects_boolean_and_extra_fields() -> None:
    payload = {
        "company_id": "TCS",
        "current_metadata": {
            "period_end": "2026-03-31",
            "period_type": "ANNUAL",
            "statement_basis": "CONSOLIDATED",
            "source_type": "FILING",
            "source_reference": "TCS-FY26",
        },
        "income_statement": {
            "revenue_from_operations": True,
        },
        "unexpected_extra": 123,
    }
    response = client.post("/api/v1/financial/analyze", json=payload)
    assert response.status_code == 422
