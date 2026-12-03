from datetime import date

import pytest
from fastapi.testclient import TestClient

from src.financial.enums import ValidityStatus
from src.liquidation.enums import AssetClass, AssetType
from src.main import app
from src.portfolio import (
    HoldingPositionInput,
    PortfolioConstructionConfig,
    PortfolioValuationRequest,
    evaluate_portfolio,
)

client = TestClient(app)


def test_portfolio_diversification_active_share_and_construction_caps() -> None:
    req = PortfolioValuationRequest(
        portfolio_id="PORT_CONST",
        valuation_date=date(2026, 4, 15),
        holdings=[
            HoldingPositionInput(
                holding_id="T1",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="TECH",
                market_value=50_000.0,  # w_old = 0.50
                score=0.90,
                benchmark_weight=0.40,
            ),
            HoldingPositionInput(
                holding_id="T2",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="TECH",
                market_value=25_000.0,  # w_old = 0.25
                score=0.60,
                benchmark_weight=0.30,
            ),
            HoldingPositionInput(
                holding_id="F1",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="FINANCE",
                market_value=25_000.0,  # w_old = 0.25
                score=0.50,
                benchmark_weight=0.30,
            ),
        ],
        correlation_assets=["T1", "T2", "F1"],
        correlation_matrix=[
            [1.0, 0.8, 0.2],
            [0.8, 1.0, 0.2],
            [0.2, 0.2, 1.0],
        ],
        construction_config=PortfolioConstructionConfig(
            max_single_name_weight=0.45,
            sector_caps={"TECH": 0.60, "FINANCE": 0.50},
            transaction_cost_rate=0.002,
        ),
        gross_expected_or_realized_return=0.12,
    )
    res = evaluate_portfolio(req)
    assert res.overall_status == ValidityStatus.VALID
    assert res.diversification_status == ValidityStatus.VALID
    assert res.diversification_score is not None and 0.0 < res.diversification_score < 1.0
    # ActiveShare = 0.5 * (|0.5-0.4| + |0.25-0.3| + |0.25-0.3|) = 0.10
    assert res.active_share == pytest.approx(0.10)
    assert res.active_share_status == ValidityStatus.VALID

    assert res.construction is not None
    assert res.construction.feasible is True
    assert res.construction.caps_applied is True
    tw = res.construction.target_weights
    assert sum(tw.values()) == pytest.approx(1.0)
    assert all(w <= 0.45 + 1e-6 for w in tw.values())
    assert tw["T1"] + tw["T2"] <= 0.60 + 1e-6
    assert tw["F1"] <= 0.50 + 1e-6
    assert res.construction.turnover is not None and res.construction.turnover > 0.0
    assert res.construction.net_return == pytest.approx(
        0.12 - 0.002 * res.construction.turnover
    )


def test_infeasible_caps_and_invalid_correlation_fail_explicitly() -> None:
    req = PortfolioValuationRequest(
        portfolio_id="PORT_BADCAPS",
        valuation_date=date(2026, 4, 15),
        holdings=[
            HoldingPositionInput(
                holding_id="A",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="TECH",
                market_value=50_000.0,
                score=0.80,
            ),
            HoldingPositionInput(
                holding_id="B",
                asset_type=AssetType.STOCK,
                asset_class=AssetClass.EQUITY,
                sector="TECH",
                market_value=50_000.0,
                score=0.70,
            ),
        ],
        correlation_assets=["A", "WRONG"],
        correlation_matrix=[[1.0, 0.0], [0.0, 1.0]],
        construction_config=PortfolioConstructionConfig(
            max_single_name_weight=0.40,  # 2 * 0.40 = 0.80 < 1.0 infeasible
        ),
    )
    res = evaluate_portfolio(req)
    assert res.diversification_status == ValidityStatus.INVALID_INPUT
    assert res.construction is not None
    assert res.construction.feasible is False
    assert res.construction.status == ValidityStatus.INVALID_INPUT
    codes = {i.code for i in res.issues}
    assert "CORRELATION_ASSET_ID_MISMATCH" in codes
    assert "INFEASIBLE_PORTFOLIO_CONSTRAINTS" in codes


def test_portfolio_api_endpoint_happy_path_and_422() -> None:
    payload = {
        "portfolio_id": "API_PORT_1",
        "valuation_date": "2026-04-15",
        "output_unit_scale": "CRORES",
        "holdings": [
            {
                "holding_id": "RELIANCE",
                "asset_type": "stock",
                "asset_class": "equity",
                "sector": "ENERGY",
                "market_value": 60.0,
                "cost_basis_total": 50.0,
                "unit_scale": "CRORES",
                "score": 0.85,
            },
            {
                "holding_id": "LIQUID_BEES",
                "asset_type": "cash",
                "asset_class": "cash",
                "sector": "CASH",
                "market_value": 40.0,
                "cost_basis_total": 40.0,
                "unit_scale": "CRORES",
                "score": 0.40,
            },
        ],
        "correlation_matrix": [[1.0, 0.0], [0.0, 1.0]],
    }
    resp = client.post("/api/v1/portfolio/analyze", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["overall_status"] == "VALID"
    assert body["total_market_value"] == pytest.approx(100.0)
    assert body["total_unrealized_pnl"] == pytest.approx(10.0)
    assert body["diversification_score"] == pytest.approx(1.0 - (0.36 + 0.16))

    bad_payload = dict(payload)
    bad_payload["unknown_field"] = True
    bad_resp = client.post("/api/v1/portfolio/analyze", json=bad_payload)
    assert bad_resp.status_code == 422
