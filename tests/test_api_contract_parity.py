"""API contract & integration-readiness parity tests against OpenAPI & frontend handoff docs."""

from __future__ import annotations

import json
import re
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from src.core.config import Settings
from src.main import app, create_app


def test_openapi_status_codes_match_actual_route_semantics() -> None:
    """Verify OpenAPI status codes & security metadata do not bleed across GET/list vs POST routes."""
    schema = app.openapi()
    paths = schema["paths"]

    # Top-level health/ready probes remain public; /api/v1/* health/ready document BearerAuth & 401/503
    assert "security" not in paths["/health"]["get"]
    assert "401" not in paths["/health"]["get"]["responses"]
    assert paths["/api/v1/health"]["get"]["security"] == [{"BearerAuth": []}]
    assert {"200", "401", "403", "503"}.issubset(paths["/api/v1/health"]["get"]["responses"])
    assert {"200", "401", "403", "503"}.issubset(paths["/api/v1/ready"]["get"]["responses"])

    # List endpoints returning [] never falsely advertise 404 or 409
    audit_list_resp = paths["/api/v1/audit/runs"]["get"]["responses"]
    assert "404" not in audit_list_resp and "409" not in audit_list_resp

    snap_list_resp = paths["/api/v1/portfolio/{portfolio_id}/snapshots"]["get"]["responses"]
    assert "404" not in snap_list_resp
    assert "409" not in snap_list_resp
    assert "413" not in snap_list_resp

    # Parameterless calibration diagnostics GET never advertises 409 or 413
    diag_resp = paths["/api/v1/liquidation/calibration-diagnostics"]["get"]["responses"]
    assert "409" not in diag_resp
    assert "413" not in diag_resp

    # Audited calculation POST routes DO advertise 409 + Idempotency-Key + X-Audit-ID
    rebal_post = paths["/api/v1/portfolio/rebalance-proposal"]["post"]
    assert "409" in rebal_post["responses"]
    assert "X-Audit-ID" in rebal_post["responses"]["200"]["headers"]


def test_input_snapshot_rejects_non_finite_floats_and_deep_nesting(tmp_path: Path) -> None:
    """Reject raw JSON NaN/Infinity and overly nested payloads with 422 before hashing or DB write."""
    db_file = tmp_path / "nan_guard.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    local_app = create_app(settings_override=Settings(DATABASE_URL=db_url))
    with TestClient(local_app, raise_server_exceptions=False) as client:
        for bad_literal in ("NaN", "Infinity", "-Infinity"):
            # Both strict FiniteFloat routes and arbitrary dict persistence routes return 422 (never 500!)
            risk_res = client.post(
                "/api/v1/risk/metrics",
                content=f'{{"returns":[0.01, {bad_literal}, 0.02, 0.01]}}',
                headers={"Content-Type": "application/json"},
            )
            assert risk_res.status_code == 422

            raw = (
                '{"entity_id":"TCS","source_domain":"FILING","period_end":"2026-03-31",'
                '"available_as_of":"2026-04-01","statement_basis":"CONSOLIDATED",'
                f'"normalized_payload_json":{{"metrics":[{{"rev":{bad_literal}}}]}}}}'
            )
            res = client.post(
                "/api/v1/audit/input-snapshots",
                content=raw,
                headers={"Content-Type": "application/json"},
            )
            assert res.status_code == 422

        # Excessive nesting depth > 12 must also reject cleanly with 422
        nested: dict[str, object] = {"leaf": 1.0}
        for _ in range(13):
            nested = {"child": nested}
        deep_res = client.post(
            "/api/v1/audit/input-snapshots",
            json={
                "entity_id": "TCS",
                "source_domain": "FILING",
                "period_end": "2026-03-31",
                "available_as_of": "2026-04-01",
                "statement_basis": "CONSOLIDATED",
                "normalized_payload_json": nested,
            },
        )
        assert deep_res.status_code == 422


def test_frontend_handoff_doc_json_examples_execute_cleanly() -> None:
    """Execute all 4 JSON request examples from frontend-integration-handoff.md against FastAPI."""
    repo_root = Path(__file__).resolve().parents[1]
    handoff_text = (repo_root / "docs" / "architecture" / "frontend-integration-handoff.md").read_text(
        encoding="utf-8"
    )
    json_blocks = re.findall(r"```json\s*(\{.*?\})\s*```", handoff_text, flags=re.DOTALL)
    assert len(json_blocks) == 4
    payloads = [json.loads(block) for block in json_blocks]

    with TestClient(app) as client:
        r_risk = client.post("/api/v1/risk/metrics", json=payloads[0])
        assert r_risk.status_code == 200
        assert "annualized_volatility" in r_risk.json()

        r_rebal = client.post("/api/v1/portfolio/rebalance-proposal", json=payloads[1])
        assert r_rebal.status_code == 200
        rebal_body = r_rebal.json()
        assert rebal_body["execution_mode"] == "PROPOSAL_ONLY"
        assert "holdings" in rebal_body and len(rebal_body["holdings"]) == 2

        r_gold = client.post("/api/v1/recommendations/gold", json=payloads[2])
        assert r_gold.status_code == 200
        gold_body = r_gold.json()
        assert gold_body["overall_status"] in {"VALID", "LOW_CONFIDENCE"}
        assert gold_body["decision_score"] is not None
        assert gold_body["recommendation"] is not None

        r_fin = client.post("/api/v1/financial/analyze", json=payloads[3])
        assert r_fin.status_code == 200
        assert r_fin.json()["scope_status"] == "VALID"
