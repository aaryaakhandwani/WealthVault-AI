from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)


def test_gold_recommendation_endpoint_happy_and_partial_and_422() -> None:
    payload = {
        "asset_symbol": "GLD",
        "evaluation_date": "2026-05-01",
        "forward": {"expected_change_pct": 8.0, "current_price": 220.0},
        "risk": {
            "volatility_score": 0.20,
            "max_drawdown_1y": 0.08,
            "gold_daily_returns_3y": [0.001] * 252,
            "tail_corr_gold_equity": -0.3,
        },
        "technical": {
            "trend": "Uptrend",
            "rsi_signal": "Oversold",
            "macd_signal": "Bullish",
        },
        "macro": {
            "real_rate_regime": "NEGATIVE",
            "risk_regime": "RISK_OFF",
        },
        "model_quality": {
            "mape": 4.0,
            "error_series": [-0.5, 0.2, 0.3],
            "coverage_years": 9.0,
            "regime_match_score": 0.85,
        },
    }
    resp = client.post("/api/v1/recommendations/gold", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["asset_symbol"] == "GLD"
    assert body["overall_status"] == "VALID"
    assert body["decision_score"] > 0.70
    assert body["recommendation"] in ("BUY", "STRONG_BUY")

    # Partial payload omitting macro must return MISSING_INPUT & decision_score=None (never fabricated)
    partial_payload = dict(payload)
    del partial_payload["macro"]
    partial_resp = client.post("/api/v1/recommendations/gold", json=partial_payload)
    assert partial_resp.status_code == 200
    partial_body = partial_resp.json()
    assert partial_body["overall_status"] == "MISSING_INPUT"
    assert partial_body["decision_score"] is None
    assert partial_body["recommendation"] is None

    # Invalid extra field or out-of-range volatility_score -> 422
    bad_payload = dict(payload)
    bad_payload["unknown_field"] = 1
    bad_resp = client.post("/api/v1/recommendations/gold", json=bad_payload)
    assert bad_resp.status_code == 422
