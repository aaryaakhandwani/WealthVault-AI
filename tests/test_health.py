import pytest
from datetime import datetime
from fastapi.testclient import TestClient

from src.main import app
from src.core.config import get_settings


@pytest.fixture
def client():
    """Test client fixture."""
    with TestClient(app) as test_client:
        yield test_client


def test_root_health_endpoint(client):
    """Test GET /health returns 200 and expected schema."""
    response = client.get("/health")
    assert response.status_code == 200

    data = response.json()
    settings = get_settings()

    assert data["status"] == "ok"
    assert data["environment"] == settings.ENVIRONMENT
    assert data["version"] == settings.VERSION

    # Verify timestamp parses as valid ISO datetime
    timestamp = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))
    assert isinstance(timestamp, datetime)


def test_api_v1_health_endpoint(client):
    """Test GET /api/v1/health returns 200 and expected schema."""
    settings = get_settings()
    response = client.get(f"{settings.API_V1_STR}/health")
    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "ok"
    assert data["environment"] == settings.ENVIRONMENT
    assert data["version"] == settings.VERSION
    assert "timestamp" in data


def test_readiness_and_request_id_middleware(client):
    """Verify /ready endpoints and safe X-Request-ID propagation/sanitization."""
    res_root = client.get("/ready", headers={"X-Request-ID": "trace-abc-123"})
    assert res_root.status_code == 200
    assert res_root.headers["X-Request-ID"] == "trace-abc-123"
    assert res_root.json()["status"] == "ready"
    assert res_root.json()["registered_routes"] > 5

    settings = get_settings()
    res_v1 = client.get(f"{settings.API_V1_STR}/ready", headers={"X-Request-ID": "invalid\r\nid"})
    assert res_v1.status_code == 200
    assert res_v1.json()["status"] == "ready"
    assert res_v1.headers["X-Request-ID"] != "invalid\r\nid"
    assert len(res_v1.headers["X-Request-ID"]) >= 16


def test_health_and_readiness_bind_settings_override() -> None:
    """Verify /health and /ready report per-app settings_override instead of global cached defaults."""
    from src.core.config import Settings
    from src.core.security import AuthPrincipal
    from src.main import create_app

    class _ProdVerifier:
        async def verify(self, _request):  # type: ignore[no-untyped-def]
            return AuthPrincipal(
                subject="probe-user",
                auth_mechanism="oidc_jwt",
                is_authenticated=True,
            )

    app_staging = create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            VERSION="2.4.0-staging",
        )
    )
    app_prod = create_app(
        settings_override=Settings(
            ENVIRONMENT="production",
            VERSION="3.1.0-prod",
            AUTH_ENFORCEMENT_MODE="required",
        ),
        auth_verifier=_ProdVerifier(),
    )

    with TestClient(app_staging) as c_staging, TestClient(app_prod) as c_prod:
        for path in ("/health", "/ready", "/api/v1/health", "/api/v1/ready"):
            r_staging = c_staging.get(path)
            assert r_staging.status_code == 200
            assert r_staging.json()["environment"] == "staging"
            assert r_staging.json()["version"] == "2.4.0-staging"

            r_prod = c_prod.get(path)
            assert r_prod.status_code == 200
            assert r_prod.json()["environment"] == "production"
            assert r_prod.json()["version"] == "3.1.0-prod"
