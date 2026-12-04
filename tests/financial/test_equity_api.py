"""API integration tests for POST /api/v1/financial/equity/score."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_equity_score_endpoint_happy_path_and_portfolio_construction_handoff() -> None:
    """Verify POST /api/v1/financial/equity/score and downstream portfolio construction."""
    payload = {
        "as_of_date": "2026-06-30",
        "macro_flags": {"macro_hv": 0, "macro_ro": 1},
        "policy": {"sector_de_thresholds": {"TECH": 0.5}},
        "stocks": [
            {
                "ticker": "TCS",
                "sector": "TECH",
                "available_as_of": "2026-05-15",
                "prices": {
                    "current_price": 4000.0,
                    "ma50": 3800.0,
                    "ret_1m": 0.06,
                    "ret_3m": 0.14,
                    "ret_6m": 0.22,
                    "annualized_volatility_1y": 0.16,
                },
                "fundamentals": {
                    "net_income_latest": 45000.0,
                    "equity_latest": 95000.0,
                    "revenue_latest": 250000.0,
                    "revenue_1y_ago": 220000.0,
                    "operating_profit_latest": 60000.0,
                    "rnd_expense_latest": 5000.0,
                    "debt_latest": 8000.0,
                },
                "quarterly": {
                    "revenue_q0": 65000.0,
                    "revenue_q_minus_4": 58000.0,
                    "eps_q0": 32.0,
                    "eps_q_minus_4": 28.0,
                    "operating_profit_q0": 16000.0,
                    "operating_profit_q_minus_4": 13500.0,
                },
                "usp": {"last_3y_net_incomes": [38000.0, 42000.0, 45000.0]},
            },
            {
                "ticker": "INFY",
                "sector": "TECH",
                "available_as_of": "2026-05-15",
                "prices": {
                    "current_price": 1500.0,
                    "ma50": 1600.0,
                    "ret_1m": -0.02,
                    "ret_3m": 0.01,
                    "ret_6m": 0.04,
                    "annualized_volatility_1y": 0.22,
                },
                "fundamentals": {
                    "roe": 0.28,
                    "rev_growth_yoy": 0.07,
                    "profit_margin": 0.21,
                    "rnd_intensity": 0.01,
                    "debt_to_equity": 0.12,
                },
                "quarterly": {
                    "rev_yoy": 0.06,
                    "eps_yoy": 0.04,
                    "margin_level_q0": 0.21,
                    "margin_change_yoy": -0.005,
                },
                "usp": {"profitable_years_last_3": 3},
            },
        ],
    }

    resp = client.post("/api/v1/financial/equity/score", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["results"]) == 2
    by_t = {r["ticker"]: r for r in body["results"]}
    assert by_t["TCS"]["decision_score"] > by_t["INFY"]["decision_score"]
    assert by_t["TCS"]["macro_weights"] == {
        "w_fundamental": 0.4,
        "w_momentum": 0.5,
        "w_risk": 0.1,
        "macro_hv": 0,
        "macro_ro": 1,
    }

    # Verify scored output integrates directly into POST /api/v1/portfolio/analyze construction
    port_resp = client.post(
        "/api/v1/portfolio/analyze",
        json={
            "portfolio_id": "EQ-HANDOFF-1",
            "valuation_date": "2026-06-30",
            "holdings": [
                {
                    "holding_id": r["ticker"],
                    "asset_type": "stock",
                    "asset_class": "equity",
                    "sector": r["sector"],
                    "quantity": 100.0,
                    "current_price": 1000.0,
                    "score": r["decision_score"],
                }
                for r in body["results"]
            ],
            "construction_config": {"selection_percentile": 0.0},
        },
    )
    assert port_resp.status_code == 200
    target_weights = port_resp.json()["construction"]["target_weights"]
    assert target_weights["TCS"] > target_weights["INFY"]


def test_equity_score_endpoint_rejects_lookahead_duplicates_and_invalid_types() -> None:
    """Reject lookahead dates, duplicate tickers, booleans, and extra fields with 422."""
    lookahead = client.post(
        "/api/v1/financial/equity/score",
        json={
            "as_of_date": "2026-06-30",
            "macro_flags": {"macro_hv": 0, "macro_ro": 0},
            "stocks": [
                {"ticker": "LATE", "sector": "IT", "available_as_of": "2026-07-05"}
            ],
        },
    )
    assert lookahead.status_code == 422

    dup = client.post(
        "/api/v1/financial/equity/score",
        json={
            "as_of_date": "2026-06-30",
            "macro_flags": {"macro_hv": 0, "macro_ro": 0},
            "stocks": [
                {"ticker": "DUP", "sector": "IT"},
                {"ticker": "DUP", "sector": "IT"},
            ],
        },
    )
    assert dup.status_code == 422

    bool_or_extra = client.post(
        "/api/v1/financial/equity/score",
        json={
            "as_of_date": "2026-06-30",
            "macro_flags": {"macro_hv": 0, "macro_ro": 0},
            "unexpected": 1,
            "stocks": [{"ticker": "A", "sector": "IT", "fundamentals": {"roe": True}}],
        },
    )
    assert bool_or_extra.status_code == 422
