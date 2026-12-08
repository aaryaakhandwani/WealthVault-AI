"""Tests for DB pool/timeout safety config, PostgreSQL connect_args, and structured logging."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from src.core.config import Settings
from src.core.logging_config import JsonLogFormatter, configure_logging
from src.core.preflight import run_preflight_checks
from src.core.security import AuthPrincipal
from src.db import build_postgres_connect_args, create_db_engine
from src.main import create_app


class _ProdTestVerifier:
    async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
        return AuthPrincipal(
            subject="ops-checker",
            auth_mechanism="oidc_jwt",
            scopes=frozenset({"api:write"}),
            tenant_id="t-ops",
            is_authenticated=True,
        )


def test_settings_validate_db_pool_timeouts_and_logging_bounds() -> None:
    """Reject out-of-range pool/timeout values and unsupported log formats/levels."""
    defaults = Settings()
    assert defaults.DATABASE_POOL_RECYCLE_SECONDS == 1800
    assert defaults.DATABASE_POOL_TIMEOUT_SECONDS == 30
    assert defaults.DATABASE_CONNECT_TIMEOUT_SECONDS == 10
    assert defaults.DATABASE_STATEMENT_TIMEOUT_MS == 30_000
    assert defaults.LOG_FORMAT == "text"
    assert defaults.LOG_LEVEL == "INFO"

    normalized = Settings(LOG_FORMAT=" JSON ", LOG_LEVEL=" warning ")
    assert normalized.LOG_FORMAT == "json"
    assert normalized.LOG_LEVEL == "WARNING"

    for kwargs in [
        {"DATABASE_POOL_RECYCLE_SECONDS": 59},
        {"DATABASE_POOL_TIMEOUT_SECONDS": 0},
        {"DATABASE_CONNECT_TIMEOUT_SECONDS": 0},
        {"DATABASE_STATEMENT_TIMEOUT_MS": -1},
        {"DATABASE_STATEMENT_TIMEOUT_MS": 600_001},
        {"LOG_FORMAT": "xml"},
        {"LOG_LEVEL": "TRACE"},
    ]:
        with pytest.raises(ValidationError):
            Settings(**kwargs)  # type: ignore[arg-type]


def test_build_postgres_connect_args_and_engine_pool_options(tmp_path: Path) -> None:
    """Verify libpq args respect driver support and explicit URL parameters without changing SQLite."""
    assert build_postgres_connect_args("sqlite:///test.db") == {}
    assert build_postgres_connect_args("postgresql+pg8000://u:p@localhost/db") == {}

    pg_args = build_postgres_connect_args(
        "postgresql+psycopg://u:p@localhost:5432/wealthvault",
        connect_timeout_seconds=12,
        statement_timeout_ms=25_000,
    )
    assert pg_args == {
        "connect_timeout": 12,
        "options": "-c statement_timeout=25000",
    }

    # Explicit URL query params take precedence without duplicate flags
    override_args = build_postgres_connect_args(
        "postgresql+psycopg://u:p@localhost:5432/db?connect_timeout=2&options=-c%20statement_timeout%3D5000",
        connect_timeout_seconds=15,
        statement_timeout_ms=30_000,
    )
    assert override_args == {}

    # Statement timeout 0 disables injecting options cleanly
    no_stmt_args = build_postgres_connect_args(
        "postgresql://u:p@localhost:5432/db",
        connect_timeout_seconds=7,
        statement_timeout_ms=0,
    )
    assert no_stmt_args == {"connect_timeout": 7}

    # Verify PostgreSQL QueuePool configuration via SQLAlchemy Engine inspection (no live connection)
    pg_engine = create_db_engine(
        "postgresql+psycopg://u:p@localhost:5432/wealthvault",
        pool_size=7,
        max_overflow=12,
        pool_recycle=900,
        pool_timeout=15,
        connect_timeout_seconds=8,
        statement_timeout_ms=20_000,
    )
    try:
        assert pg_engine.pool.size() == 7  # type: ignore[attr-defined]
        assert pg_engine.pool._recycle == 900  # type: ignore[attr-defined]
        assert pg_engine.pool._timeout == 15  # type: ignore[attr-defined]
    finally:
        pg_engine.dispose()

    # SQLite continues working unchanged
    sqlite_engine = create_db_engine(f"sqlite:///{(tmp_path / 'ok.db').as_posix()}")
    try:
        with sqlite_engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT 1").scalar() == 1
    finally:
        sqlite_engine.dispose()


def test_json_logging_emits_safe_correlation_metadata_and_redacts_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify LOG_FORMAT=json configures idempotent handler and never serializes secrets/payloads."""
    app = create_app(
        settings_override=Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            AUTH_ENFORCEMENT_MODE="required",
            LOG_FORMAT="json",
            LOG_LEVEL="INFO",
            ALLOWED_ORIGINS=["https://app.wealthvault.example"],
        ),
        auth_verifier=_ProdTestVerifier(),
    )
    try:
        pkg_logger = logging.getLogger("wealthvault")
        managed_handlers = [h for h in pkg_logger.handlers if getattr(h, "_wealthvault_managed", False)]
        assert len(managed_handlers) == 1
        formatter = managed_handlers[0].formatter
        assert isinstance(formatter, JsonLogFormatter)

        with caplog.at_level(logging.INFO, logger="wealthvault.api"):
            with TestClient(app) as client:
                resp = client.post(
                    "/api/v1/risk/metrics",
                    headers={
                        "Authorization": "Bearer secret-raw-jwt-token",
                        "X-Request-ID": "req-json-01",
                    },
                    json={"subject_id": "PRIVATE_ACCOUNT_NAME", "returns": [0.01, -0.01, 0.02, 0.005]},
                )
                assert resp.status_code == 200
                ready = client.get("/ready")
                assert ready.status_code == 200

        req_records = [
            r for r in caplog.records if r.name == "wealthvault.api" and "http_request" in r.getMessage()
        ]
        assert len(req_records) >= 2
        rendered = formatter.format(req_records[0])
        parsed = json.loads(rendered)
        assert parsed["level"] == "INFO"
        assert parsed["request_id"] == "req-json-01"
        assert parsed["tenant_id"] == "t-ops"
        assert parsed["path"] == "/api/v1/risk/metrics"
        assert parsed["status_code"] == 200
        assert "secret-raw-jwt-token" not in rendered
        assert "PRIVATE_ACCOUNT_NAME" not in rendered
    finally:
        # Restore text mode idempotently for subsequent tests
        configure_logging(log_format="text", log_level="INFO")


def test_preflight_warns_when_production_statement_timeout_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Preflight warns (non-blocking) when DATABASE_STATEMENT_TIMEOUT_MS=0 in production."""
    s = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://auth.example.com/",
        OIDC_AUDIENCE="wealthvault",
        OIDC_JWKS_URL="https://auth.example.com/.well-known/jwks.json",
        TRUSTED_HOSTS=["api.wealthvault.example"],
        DATABASE_URL="postgresql+psycopg://u:p@127.0.0.1:1/wealthvault?connect_timeout=1",
        DATABASE_STATEMENT_TIMEOUT_MS=0,
    )
    monkeypatch.setattr("src.core.preflight.check_database_health", lambda _eng: (False, "OperationalError"))
    rep = run_preflight_checks(s, check_db=True)
    assert any(
        c.name == "database_statement_timeout" and c.status == "WARN" for c in rep.checks
    )
