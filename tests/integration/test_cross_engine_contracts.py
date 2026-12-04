"""Cross-engine integration & API contract tests across Finance, Portfolio, MF, and Liquidation."""

from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_cross_engine_api_pipeline_contracts() -> None:
    """Verify consistent health, financial, portfolio, mutual fund, and liquidation endpoints."""
    health = client.get("/api/v1/health")
    assert health.status_code == 200

    # 1. Fundamental health check for underlying equity holding
    fin_resp = client.post(
        "/api/v1/financial/analyze",
        json={
            "company_id": "QUALITY_EQ",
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
            "income_statement": {
                "total_operating_revenue": 1000.0,
                "ebit": 220.0,
                "depreciation_amortisation": 30.0,
                "finance_costs": 10.0,
                "profit_before_tax": 210.0,
                "income_tax_expense": 52.5,
                "profit_after_tax": 157.5,
            },
            "balance_sheet": {
                "total_assets": 1200.0,
                "total_equity_and_liabilities": 1200.0,
                "current_assets": 500.0,
                "inventory": 100.0,
                "cash_and_cash_equivalents": 150.0,
                "current_liabilities": 200.0,
                "total_borrowings_reported": 100.0,
                "total_equity": 750.0,
            },
        },
    )
    assert fin_resp.status_code == 200
    assert fin_resp.json()["scope_status"] == "VALID"

    # 2. Portfolio multi-asset aggregation reusing shared AssetClass/AssetType/UnitScale
    port_resp = client.post(
        "/api/v1/portfolio/analyze",
        json={
            "portfolio_id": "UNIFIED_PORT",
            "valuation_date": "2026-04-15",
            "output_unit_scale": "RUPEES",
            "holdings": [
                {
                    "holding_id": "QUALITY_EQ",
                    "asset_type": "stock",
                    "asset_class": "equity",
                    "sector": "TECH",
                    "quantity": 100.0,
                    "current_price": 2500.0,
                    "cost_basis_price": 2000.0,
                    "score": 0.85,
                },
                {
                    "holding_id": "MF_CORE",
                    "asset_type": "MF",
                    "asset_class": "equity",
                    "sector": "CORE_MF",
                    "market_value": 150000.0,
                    "cost_basis_total": 120000.0,
                    "score": 0.78,
                },
                {
                    "holding_id": "LIQUID_DEBT",
                    "asset_type": "cash",
                    "asset_class": "cash",
                    "sector": "CASH",
                    "market_value": 100000.0,
                    "cost_basis_total": 100000.0,
                    "score": 0.45,
                },
            ],
            "correlation_matrix": [
                [1.0, 0.3, 0.0],
                [0.3, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],
        },
    )
    assert port_resp.status_code == 200
    port_body = port_resp.json()
    assert port_body["overall_status"] == "VALID"
    assert port_body["total_market_value"] == 500000.0

    # 3. 12-Layer Mutual Fund evaluation for the fund holding
    mf_resp = client.post(
        "/api/v1/portfolio/mutual-funds/evaluate",
        json={
            "evaluation_date": "2026-04-15",
            "funds": [
                {
                    "fund_id": "MF_CORE",
                    "category": "Large Cap",
                    "expense_ratio": 0.005,
                    "primitives": {"sharpe_3y": 1.4, "alpha_mean": 0.03},
                },
                {
                    "fund_id": "MF_PEER",
                    "category": "Large Cap",
                    "expense_ratio": 0.015,
                    "primitives": {"sharpe_3y": 0.7, "alpha_mean": -0.01},
                },
            ],
        },
    )
    assert mf_resp.status_code == 200
    assert mf_resp.json()["fund_count"] == 2

    # 4. Smart Liquidation Phase 2 endpoint fed directly from Portfolio Valuation outputs
    diag = client.get(
        "/api/v1/liquidation/calibration-diagnostics",
        params={"market_state": "RISK_OFF", "urgency_days": 1},
    )
    assert diag.status_code == 200
    assert diag.json()["high_tier_reachable_from_base"] is True

    holdings_by_id = {h["holding_id"]: h for h in port_body["holdings"]}
    liq_resp = client.post(
        "/api/v1/liquidation/plan",
        json={
            "required_amount": 100000.0,
            "market_state": "RISK_OFF",
            "urgency_days": 1,
            "assets": [
                {
                    "asset_id": "QUALITY_EQ",
                    "asset_type": holdings_by_id["QUALITY_EQ"]["asset_type"],
                    "asset_class": holdings_by_id["QUALITY_EQ"]["asset_class"],
                    "timestamp": "2026-04-15T10:00:00Z",
                    "current_value": holdings_by_id["QUALITY_EQ"]["market_value"],
                    "purchase_value": holdings_by_id["QUALITY_EQ"]["cost_basis_total"],
                    "liquidity": 0.10,
                    "expected_return": 0.25,
                    "volatility": 0.10,
                    "max_drawdown": 0.05,
                    "loss_probability": 0.05,
                    "tax_rate": 0.30,
                    "lock_in": False,
                    "maturity": False,
                    "sell_allowed": True,
                },
                {
                    "asset_id": "MF_CORE",
                    "asset_type": holdings_by_id["MF_CORE"]["asset_type"],
                    "asset_class": holdings_by_id["MF_CORE"]["asset_class"],
                    "timestamp": "2026-04-15T10:00:00Z",
                    "current_value": holdings_by_id["MF_CORE"]["market_value"],
                    "purchase_value": holdings_by_id["MF_CORE"]["cost_basis_total"],
                    "liquidity": 1.0,
                    "expected_return": -0.05,
                    "volatility": 0.45,
                    "max_drawdown": 0.35,
                    "loss_probability": 0.80,
                    "tax_rate": 0.0,
                    "lock_in": False,
                    "maturity": False,
                    "sell_allowed": True,
                },
                {
                    "asset_id": "LIQUID_DEBT",
                    "asset_type": holdings_by_id["LIQUID_DEBT"]["asset_type"],
                    "asset_class": holdings_by_id["LIQUID_DEBT"]["asset_class"],
                    "timestamp": "2026-04-15T10:00:00Z",
                    "current_value": holdings_by_id["LIQUID_DEBT"]["market_value"],
                    "purchase_value": holdings_by_id["LIQUID_DEBT"]["cost_basis_total"],
                    "liquidity": 1.0,
                    "expected_return": 0.04,
                    "volatility": 0.02,
                    "max_drawdown": 0.01,
                    "loss_probability": 0.05,
                    "tax_rate": 0.0,
                    "lock_in": False,
                    "maturity": False,
                    "sell_allowed": True,
                },
            ],
        },
    )
    assert liq_resp.status_code == 200
    liq_body = liq_resp.json()
    assert liq_body["requested_amount"] == 100000.0
    assert {s["asset_id"] for s in liq_body["scores"]} == {"QUALITY_EQ", "MF_CORE", "LIQUID_DEBT"}
