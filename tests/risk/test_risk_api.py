"""Tests for Risk Engine FastAPI endpoints (/risk/metrics, /risk/regime, /risk/stress)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from src.core.config import Settings
from src.main import create_app

client = TestClient(create_app())


def test_risk_metrics_endpoint_prices_returns_and_omitted_edge_cases() -> None:
    """Verify /risk/metrics from prices, returns-only omissions, zero-variance Sortino/Sharpe, and 422s."""
    # Price series with a drawdown + full recovery
    prices = [100.0, 110.0, 99.0, 105.0, 112.0, 108.0, 115.0]
    res = client.post(
        "/api/v1/risk/metrics",
        json={"subject_id": "NIFTY50", "prices": prices, "confidence_level": 0.95},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["observation_count"] == len(prices)
    assert body["return_count"] == len(prices) - 1
    assert body["annualized_volatility"] > 0.0
    assert body["max_drawdown"] > 0.0
    assert body["average_recovery_days"] is not None
    assert body["sharpe_ratio"] is not None
    assert body["sortino_ratio"] is not None
    assert body["historical_var"]["var_loss"] > 0.0
    assert body["volatility_clustering"] is not None

    # Constant positive returns omit Sharpe/Sortino cleanly without 500 or fabricated numbers
    flat_res = client.post(
        "/api/v1/risk/metrics",
        json={"returns": [0.01, 0.01, 0.01, 0.01]},
    )
    assert flat_res.status_code == 200
    flat_body = flat_res.json()
    assert flat_body["max_drawdown"] is None
    assert flat_body["sharpe_ratio"] is None
    assert flat_body["sortino_ratio"] is None
    assert flat_body["volatility_clustering"] is None
    assert len(flat_body["notes"]) >= 3

    # Providing both prices and returns or non-positive price fails 422
    assert (
        client.post(
            "/api/v1/risk/metrics",
            json={"prices": [100.0, 101.0], "returns": [0.01]},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/risk/metrics",
            json={"prices": [100.0, 0.0]},
        ).status_code
        == 422
    )


def test_risk_regime_and_stress_endpoints() -> None:
    """Verify /risk/regime requires explicit thresholds and /risk/stress evaluates shocks & crashes."""
    # Missing thresholds must fail 422 (no hidden defaults per PRQ-07)
    assert (
        client.post(
            "/api/v1/risk/regime",
            json={"index_prices": [100.0] * 10},
        ).status_code
        == 422
    )

    prices = [100.0 + (i * 0.5) + ((-1) ** i) * 0.2 for i in range(60)]
    regime_res = client.post(
        "/api/v1/risk/regime",
        json={
            "index_prices": prices,
            "thresholds": {
                "sigma_low": 0.15,
                "sigma_high": 0.25,
                "dd_mild": 0.10,
                "dd_severe": 0.20,
            },
            "vol_window": 20,
            "ma_short_window": 10,
            "ma_long_window": 40,
        },
    )
    assert regime_res.status_code == 200
    r_body = regime_res.json()
    assert r_body["regime"] in {"LowVol-UpTrend", "LowVol-DownTrend", "HighVol-Correction", "Crisis"}
    assert "PRQ-07" in r_body["calibration_notice"]

    stress_res = client.post(
        "/api/v1/risk/stress",
        json={
            "asset_values": {"EQ": 60_000.0, "GOLD": 40_000.0},
            "shock_fractions": {"EQ": -0.25, "GOLD": 0.05},
            "crash_analysis": {
                "asset_returns": [-0.05, -0.04, 0.02, -0.06],
                "benchmark_returns": [-0.07, -0.05, 0.01, -0.08],
                "windows": [[0, 2], [2, 4]],
            },
        },
    )
    assert stress_res.status_code == 200
    s_body = stress_res.json()
    assert s_body["shock_scenario"]["pre_stress_value"] == 100_000.0
    assert s_body["shock_scenario"]["post_stress_value"] == 87_000.0
    assert s_body["crash_window_summary"]["weighted_mean_excess_return"] > 0.0

    # Invalid shock < -1.0 returns 422
    assert (
        client.post(
            "/api/v1/risk/stress",
            json={"asset_values": {"EQ": 100.0}, "shock_fractions": {"EQ": -1.5}},
        ).status_code
        == 422
    )


def test_risk_endpoints_persist_audit_and_enforce_idempotency(tmp_path: Path) -> None:
    """Verify /risk/metrics emits X-Audit-ID and enforces Idempotency-Key 409 conflict when DB is active."""
    db_file = tmp_path / "risk_audit.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    audited_app = create_app(settings_override=Settings(DATABASE_URL=db_url))
    with TestClient(audited_app) as audited_client:
        r1 = audited_client.post(
            "/api/v1/risk/metrics",
            headers={"Idempotency-Key": "risk-k1"},
            json={"prices": [100.0, 102.0, 98.0, 105.0]},
        )
        assert r1.status_code == 200
        assert "X-Audit-ID" in r1.headers

        conflict = audited_client.post(
            "/api/v1/risk/metrics",
            headers={"Idempotency-Key": "risk-k1"},
            json={"prices": [100.0, 104.0, 99.0, 106.0]},
        )
        assert conflict.status_code == 409
