"""Backend contract tests for OpenAPI security/header/error docs and browser CORS behavior."""

from __future__ import annotations

from fastapi.testclient import TestClient

from src.core.config import Settings
from src.main import app, create_app


def test_openapi_documents_bearer_auth_tags_errors_and_idempotency_headers() -> None:
    """Verify /openapi.json exposes complete contract metadata for external frontend codegen."""
    schema = app.openapi()

    # Security scheme documented without altering disabled-auth dev behavior
    security_schemes = schema.get("components", {}).get("securitySchemes", {})
    assert "BearerAuth" in security_schemes
    assert security_schemes["BearerAuth"]["type"] == "http"
    assert security_schemes["BearerAuth"]["scheme"] == "bearer"

    # Normalized consistent tag metadata
    tag_names = [t["name"] for t in schema.get("tags", [])]
    assert tag_names == [
        "System",
        "Audit",
        "Financial",
        "Smart Liquidation",
        "Portfolio",
        "Recommendations",
        "Risk",
    ]
    assert "ApiErrorResponse" in schema.get("components", {}).get("schemas", {})

    # /ready explicitly documents 503 degraded response
    ready_responses = schema["paths"]["/ready"]["get"]["responses"]
    assert "200" in ready_responses
    assert "503" in ready_responses

    # Calculation POST routes document Idempotency-Key + X-Request-ID + 409/401/403/503 + X-Audit-ID
    rebal_post = schema["paths"]["/api/v1/portfolio/rebalance-proposal"]["post"]
    header_names = {
        p["name"] for p in rebal_post.get("parameters", []) if p.get("in") == "header"
    }
    assert "Idempotency-Key" in header_names
    assert "X-Request-ID" in header_names
    for code in ("200", "401", "403", "409", "413", "422", "503"):
        assert code in rebal_post["responses"]
    assert "X-Audit-ID" in rebal_post["responses"]["200"]["headers"]
    assert "X-Request-ID" in rebal_post["responses"]["200"]["headers"]

    # Financial tag normalized cleanly to Title Case
    fin_post = schema["paths"]["/api/v1/financial/analyze"]["post"]
    assert fin_post["tags"] == ["Financial"]


def test_cors_allows_idempotency_key_and_exposes_audit_and_request_headers() -> None:
    """Verify CORS preflight & actual responses support browser frontend Idempotency-Key & X-Audit-ID."""
    dev_app = create_app(
        settings_override=Settings(
            ENVIRONMENT="development",
            ALLOWED_ORIGINS=["http://localhost:3000"],
        )
    )
    with TestClient(dev_app) as client:
        preflight = client.options(
            "/api/v1/risk/metrics",
            headers={
                "Origin": "http://localhost:3000",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type, Authorization, X-Request-ID, Idempotency-Key",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"
        allowed_headers = {
            h.strip().lower()
            for h in preflight.headers.get("access-control-allow-headers", "").split(",")
        }
        assert {"content-type", "authorization", "x-request-id", "idempotency-key"} <= allowed_headers

        health_resp = client.get(
            "/api/v1/health",
            headers={"Origin": "http://localhost:3000"},
        )
        assert health_resp.status_code == 200
        exposed = {
            h.strip().lower()
            for h in health_resp.headers.get("access-control-expose-headers", "").split(",")
        }
        assert {"x-request-id", "x-audit-id"} <= exposed
