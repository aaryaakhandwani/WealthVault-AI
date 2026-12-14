"""Security, safe configuration, error sanitization, and resource-limit tests."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from src.core.config import Settings
from src.core.security import AuthPrincipal
from src.main import create_app


class _TestProdVerifier:
    async def verify(self, request):  # type: ignore[no-untyped-def]
        return AuthPrincipal(
            subject="prod-test-user",
            auth_mechanism="test",
            is_authenticated=True,
        )


def test_production_settings_reject_debug_wildcard_cors_and_disabled_auth() -> None:
    """Fail closed when unsafe dev toggles are configured for production or credentialed CORS."""
    with pytest.raises(ValidationError, match="DEBUG=true is not permitted"):
        Settings(ENVIRONMENT="production", DEBUG=True, AUTH_ENFORCEMENT_MODE="required")

    with pytest.raises(ValidationError, match="Wildcard '\\*' in ALLOWED_ORIGINS"):
        Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            ALLOWED_ORIGINS=["*"],
            AUTH_ENFORCEMENT_MODE="required",
        )

    with pytest.raises(ValidationError, match="AUTH_ENFORCEMENT_MODE='required' is mandatory"):
        Settings(ENVIRONMENT="production", DEBUG=False, AUTH_ENFORCEMENT_MODE="disabled")

    with pytest.raises(ValidationError, match="CORS_ALLOW_CREDENTIALS=true"):
        Settings(
            ENVIRONMENT="development",
            ALLOWED_ORIGINS=["*"],
            CORS_ALLOW_CREDENTIALS=True,
        )

    with pytest.raises(ValidationError, match="Wildcard '\\*' in TRUSTED_HOSTS"):
        Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            TRUSTED_HOSTS=["*"],
            AUTH_ENFORCEMENT_MODE="required",
        )


def test_require_tenant_principal_enforces_tenant_claim_when_required() -> None:
    """require_tenant_principal denies tokens lacking tenant_id (403) when auth is enforced."""
    from fastapi import Depends
    from src.core.security import require_tenant_principal

    class _NoTenantVerifier:
        async def verify(self, request):  # type: ignore[no-untyped-def]
            return AuthPrincipal(
                subject="user-no-tenant",
                auth_mechanism="oidc_jwt",
                tenant_id=request.headers.get("X-Test-Tenant"),
                is_authenticated=True,
            )

    app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=_NoTenantVerifier(),
    )
    router = APIRouter()

    @router.get("/__tenant_check")
    def _tenant_route(principal: AuthPrincipal = Depends(require_tenant_principal)) -> dict[str, str]:
        return {"tenant_id": str(principal.tenant_id)}

    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/__tenant_check").status_code == 403
        ok = client.get("/__tenant_check", headers={"X-Test-Tenant": "tenant_xyz"})
        assert ok.status_code == 200
        assert ok.json()["tenant_id"] == "tenant_xyz"


def test_production_app_hides_docs_and_sets_security_headers() -> None:
    """Verify docs/openapi disabled in production, security headers present, and Cache-Control on /api/."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        ALLOWED_ORIGINS=["https://app.wealthvault.example"],
        EXPOSE_API_DOCS_IN_PRODUCTION=False,
    )
    prod_app = create_app(
        settings_override=prod_settings,
        auth_verifier=_TestProdVerifier(),
    )
    with TestClient(prod_app) as client:
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404

        r_health = client.get("/api/v1/health")
        assert r_health.status_code == 200
        assert r_health.headers["X-Content-Type-Options"] == "nosniff"
        assert r_health.headers["X-Frame-Options"] == "DENY"
        assert r_health.headers["Referrer-Policy"] == "no-referrer"
        assert r_health.headers["Cache-Control"] == "no-store"
        assert "X-Request-ID" in r_health.headers


def test_trusted_hosts_and_body_size_limits() -> None:
    """Verify TrustedHostMiddleware and MAX_REQUEST_BODY_BYTES 413 rejection."""
    settings = Settings(
        TRUSTED_HOSTS=["api.wealthvault.example"],
        MAX_REQUEST_BODY_BYTES=1024,
    )
    restricted_app = create_app(settings_override=settings)
    with TestClient(restricted_app, base_url="http://evil.attacker.example") as bad_client:
        res = bad_client.get("/health")
        assert res.status_code == 400

    with TestClient(restricted_app, base_url="http://api.wealthvault.example") as ok_client:
        assert ok_client.get("/health").status_code == 200
        oversized = ok_client.post(
            "/api/v1/recommendations/gold",
            content=b"{" + b" " * 2048 + b"}",
            headers={"Content-Type": "application/json"},
        )
        assert oversized.status_code == 413
        assert "X-Request-ID" in oversized.headers


def test_unhandled_exception_does_not_leak_internal_details() -> None:
    """Global exception handler must return generic 500 JSON + request_id without leaking internals."""
    app = create_app(
        settings_override=Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            AUTH_ENFORCEMENT_MODE="required",
        ),
        auth_verifier=_TestProdVerifier(),
    )
    faulty = APIRouter()

    @faulty.get("/__boom_test")
    def _boom() -> dict[str, str]:
        raise RuntimeError("SECRET_DB_DSN=postgres://admin:supersecret@internal/db")

    app.include_router(faulty)
    with TestClient(app, raise_server_exceptions=False) as client:
        res = client.get("/__boom_test", headers={"X-Request-ID": "req-safe-01"})
        assert res.status_code == 500
        body = res.json()
        assert body["detail"] == "Internal server error."
        assert body["request_id"] == "req-safe-01"
        assert "supersecret" not in res.text
        assert "RuntimeError" not in res.text


def test_schema_resource_bounds_reject_oversized_collections() -> None:
    """Reject oversized lists/matrices (O(N^2) / O(N) DoS payloads) with 422."""
    app = create_app()
    with TestClient(app) as client:
        # Exceed portfolio correlation_matrix cap (500)
        too_many_rows = [[1.0] for _ in range(501)]
        port_res = client.post(
            "/api/v1/portfolio/analyze",
            json={
                "portfolio_id": "DOS_CHECK",
                "valuation_date": "2026-06-30",
                "holdings": [
                    {
                        "holding_id": "A",
                        "asset_type": "stock",
                        "asset_class": "equity",
                        "market_value": 100.0,
                    }
                ],
                "correlation_matrix": too_many_rows,
            },
        )
        assert port_res.status_code == 422

        # Exceed historical_annual_revenues cap (50)
        fin_res = client.post(
            "/api/v1/financial/analyze",
            json={
                "company_id": "DOS_FIN",
                "current_metadata": {
                    "period_start": "2025-04-01",
                    "period_end": "2026-03-31",
                    "period_type": "ANNUAL",
                    "statement_basis": "CONSOLIDATED",
                    "currency": "INR",
                    "unit_scale": "CRORES",
                    "source_type": "ANNUAL_REPORT",
                    "source_reference": "AR",
                },
                "historical_annual_revenues": [
                    {"fiscal_year_end": "2025-03-31", "revenue": 100.0}
                ]
                * 51,
            },
        )
        assert fin_res.status_code == 422


def _assert_error_security_headers(
    response,
    *,
    expected_request_id: str | None = None,
) -> None:
    req_ids = response.headers.get_list("x-request-id")
    assert len(req_ids) == 1
    if expected_request_id is not None:
        assert req_ids[0] == expected_request_id
    else:
        assert len(req_ids[0]) >= 16
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["Permissions-Policy"] == "geolocation=(), microphone=(), camera=()"
    assert response.headers["Cache-Control"] == "no-store"


def test_security_header_and_request_id_parity_across_early_400_413_422_and_500() -> None:
    """Verify early 400/413, TrustedHost 400, 422 RequestValidationError, and 500 share full security headers."""
    app = create_app(
        settings_override=Settings(
            TRUSTED_HOSTS=["api.wealthvault.example"],
            MAX_REQUEST_BODY_BYTES=1024,
        )
    )
    faulty = APIRouter()

    @faulty.get("/__boom_headers")
    def _boom() -> dict[str, str]:
        raise RuntimeError("boom")

    app.include_router(faulty)

    # 1. TrustedHostMiddleware 400
    with TestClient(app, base_url="http://evil.attacker.example") as bad_host_client:
        res_host = bad_host_client.get("/health", headers={"X-Request-ID": "trace-host-400"})
        assert res_host.status_code == 400
        _assert_error_security_headers(res_host, expected_request_id="trace-host-400")

    with TestClient(app, base_url="http://api.wealthvault.example", raise_server_exceptions=False) as client:
        # 2. Early middleware 400 on malformed & negative Content-Length (even outside /api/v1)
        for bad_len in ("not-an-int", "-5"):
            res_400 = client.post(
                "/health",
                content=b"{}",
                headers={
                    "Content-Length": bad_len,
                    "X-Request-ID": "trace-early-400",
                },
            )
            assert res_400.status_code == 400
            assert res_400.json()["request_id"] == "trace-early-400"
            _assert_error_security_headers(res_400, expected_request_id="trace-early-400")

        # 3. Early middleware 413 on declared Content-Length > MAX_REQUEST_BODY_BYTES
        res_413_early = client.post(
            "/health",
            content=b"{}",
            headers={
                "Content-Length": "4096",
                "X-Request-ID": "trace-early-413",
            },
        )
        assert res_413_early.status_code == 413
        assert res_413_early.json()["request_id"] == "trace-early-413"
        _assert_error_security_headers(res_413_early, expected_request_id="trace-early-413")

        # 4. Streamed 413 via _BodyTooLargeError (exceeds MAX_REQUEST_BODY_BYTES)
        res_413_stream = client.post(
            "/api/v1/recommendations/gold",
            content=b"{" + b" " * 2048 + b"}",
            headers={
                "Content-Type": "application/json",
                "X-Request-ID": "trace-stream-413",
            },
        )
        assert res_413_stream.status_code == 413
        assert res_413_stream.json()["request_id"] == "trace-stream-413"
        _assert_error_security_headers(res_413_stream, expected_request_id="trace-stream-413")

        # 5. RequestValidationError 422 preserves standard {"detail": ...} body + single X-Request-ID + security headers
        res_422 = client.post(
            "/api/v1/recommendations/gold",
            json={},
            headers={"X-Request-ID": "trace-val-422"},
        )
        assert res_422.status_code == 422
        assert isinstance(res_422.json()["detail"], list)
        _assert_error_security_headers(res_422, expected_request_id="trace-val-422")

        # Invalid incoming X-Request-ID on 422 is replaced cleanly once (no double IDs)
        res_422_bad_id = client.post(
            "/api/v1/recommendations/gold",
            json={},
            headers={"X-Request-ID": "bad\nid"},
        )
        assert res_422_bad_id.status_code == 422
        _assert_error_security_headers(res_422_bad_id)
        assert res_422_bad_id.headers["X-Request-ID"] != "bad\nid"

        # 6. Unhandled 500 includes Cache-Control: no-store + security headers + matching single request_id
        res_500 = client.get("/__boom_headers", headers={"X-Request-ID": "trace-boom-500"})
        assert res_500.status_code == 500
        assert res_500.json()["request_id"] == "trace-boom-500"
        _assert_error_security_headers(res_500, expected_request_id="trace-boom-500")
