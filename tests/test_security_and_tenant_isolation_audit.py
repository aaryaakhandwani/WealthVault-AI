"""Adversarial security, OIDC claim validation, and cross-tenant isolation tests."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Depends
from fastapi.testclient import TestClient
from jwt import PyJWK

from src.core.config import Settings
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    InMemoryUnitOfWork,
    PersistenceValidationError,
    require_non_empty_tenant_id,
)
from src.core.security import AuthPrincipal, OidcJwtAuthVerifier, require_scopes
from src.main import create_app


class _StaticJwkClient:
    def __init__(self, keys_by_kid: dict[str, Any]) -> None:
        self._keys_by_kid = keys_by_kid

    def get_signing_key_from_jwt(self, token: str) -> PyJWK:
        kid = jwt.get_unverified_header(token).get("kid")
        if not kid or kid not in self._keys_by_kid:
            raise jwt.PyJWKClientError(f"Unknown key id: {kid!r}")
        return PyJWK(self._keys_by_kid[kid])


def _setup_migrated_sqlite_app(
    tmp_path: Path,
    *,
    auth_mode: str = "required",
    verifier: Any = None,
) -> Any:
    db_file = tmp_path / "sec_audit.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            AUTH_ENFORCEMENT_MODE=auth_mode,  # type: ignore[arg-type]
            DATABASE_URL=db_url,
        ),
        auth_verifier=verifier,
    )


def test_require_non_empty_tenant_id_blocks_control_chars_and_overlong_ids() -> None:
    """Tenant ID normalization rejects blanks, >64 chars, and ASCII control characters."""
    assert require_non_empty_tenant_id("  org_01  ") == "org_01"
    assert require_non_empty_tenant_id("a" * 64) == "a" * 64

    for bad in ("", "   ", "a" * 65, "org\x00evil", "org\nfake", "org\rfake", 123, None):
        with pytest.raises(PersistenceValidationError):
            require_non_empty_tenant_id(bad)


def test_oidc_verifier_rejects_malformed_scope_tenant_sub_claims_and_none_alg() -> None:
    """Adversarial JWT claims (bool/int scopes, control chars, >64 tenant, alg=none) fail 401."""
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key(), as_dict=True)
    jwk["kid"] = "rsa-1"

    verifier = OidcJwtAuthVerifier(
        issuer="https://auth.example.com/",
        audience="wealthvault-api",
        jwk_client=_StaticJwkClient({"rsa-1": jwk}),  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError, match="tenant_claim and scope_claim"):
        OidcJwtAuthVerifier(
            issuer="https://auth.example.com/",
            audience="wealthvault-api",
            jwk_client=_StaticJwkClient({"rsa-1": jwk}),  # type: ignore[arg-type]
            tenant_claim="   ",
        )

    app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=verifier,
    )
    now = int(time.time())
    base_claims = {
        "sub": "user-1",
        "iss": "https://auth.example.com/",
        "aud": "wealthvault-api",
        "exp": now + 300,
        "tenant_id": "tenant-a",
    }

    adversarial_payloads = [
        {**base_claims, "scope": ["portfolio:read", 123]},
        {**base_claims, "scope": [True]},
        {**base_claims, "scope": {"admin": True}},
        {**base_claims, "scope": "portfolio:read\nadmin:all"},
        {**base_claims, "scp": ["ok", 99]},
        {**base_claims, "tenant_id": "x" * 65},
        {**base_claims, "tenant_id": "tenant-a\x00spoof"},
        {**base_claims, "sub": "user\r\nspoof"},
        {**base_claims, "sub": "u" * 257},
    ]

    with TestClient(app) as client:
        for claims in adversarial_payloads:
            tok = jwt.encode(claims, priv, algorithm="RS256", headers={"kid": "rsa-1"})
            res = client.get("/api/v1/health", headers={"Authorization": f"Bearer {tok}"})
            assert res.status_code == 401
            assert res.headers.get("WWW-Authenticate") == "Bearer"

        # Unsigned JWT (alg=none) rejected with 401
        unsigned_tok = jwt.encode(base_claims, None, algorithm="none")  # type: ignore[arg-type]
        res_none = client.get(
            "/api/v1/health", headers={"Authorization": f"Bearer {unsigned_tok}"}
        )
        assert res_none.status_code == 401


def test_authenticated_principal_without_tenant_fails_closed_even_when_mode_disabled(
    tmp_path: Path,
) -> None:
    """When an AuthVerifier authenticates a caller, missing tenant_id must fail 403 even if mode=disabled."""
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key(), as_dict=True)
    jwk["kid"] = "rsa-1"
    verifier = OidcJwtAuthVerifier(
        issuer="https://auth.example.com/",
        audience="wealthvault-api",
        jwk_client=_StaticJwkClient({"rsa-1": jwk}),  # type: ignore[arg-type]
    )
    app = _setup_migrated_sqlite_app(tmp_path, auth_mode="disabled", verifier=verifier)

    @app.get("/api/v1/_scoped_only", dependencies=[Depends(require_scopes("admin:write"))])
    def _scoped_only() -> dict[str, bool]:
        return {"ok": True}

    now = int(time.time())
    token_no_tenant = jwt.encode(
        {
            "sub": "staging-user",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
            "scope": "portfolio:read",
        },
        priv,
        algorithm="RS256",
        headers={"kid": "rsa-1"},
    )
    headers = {"Authorization": f"Bearer {token_no_tenant}"}

    with TestClient(app) as client:
        # Must NOT fall back to "default" tenant on either audited POST or DB routes
        r_calc = client.post(
            "/api/v1/risk/metrics",
            headers=headers,
            json={"returns": [0.01, -0.01, 0.02, 0.005]},
        )
        assert r_calc.status_code == 403

        r_snap = client.post(
            "/api/v1/portfolio/snapshots",
            headers=headers,
            json={"portfolio_id": "P1", "snapshot_date": "2026-05-01", "total_value_inr": 100.0},
        )
        assert r_snap.status_code == 403

        # Scoped dependency also rejects authenticated principal missing scope even in disabled mode
        assert client.get("/api/v1/_scoped_only", headers=headers).status_code == 403


def test_cross_tenant_isolation_spoof_rejection_and_blank_path_guards(tmp_path: Path) -> None:
    """Verify spoofed body tenant_id rejection (422), blank path 422s, and InMemory/DB tenant bounds."""
    class _FixedTenantVerifier:
        async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
            tid = request.headers.get("X-Test-Tenant", "tenant-attacker")
            return AuthPrincipal(
                subject="tester",
                auth_mechanism="test",
                tenant_id=tid,
                is_authenticated=True,
            )

    app = _setup_migrated_sqlite_app(tmp_path, auth_mode="required", verifier=_FixedTenantVerifier())

    with TestClient(app) as client:
        # Attacker cannot supply a body `tenant_id` to impersonate victim tenant (extra="forbid" -> 422)
        assert (
            client.post(
                "/api/v1/portfolio/snapshots",
                headers={"X-Test-Tenant": "tenant-attacker"},
                json={
                    "tenant_id": "tenant-victim",
                    "portfolio_id": "P1",
                    "snapshot_date": "2026-05-01",
                    "total_value_inr": 5000.0,
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/audit/input-snapshots",
                headers={"X-Test-Tenant": "tenant-attacker"},
                json={
                    "tenant_id": "tenant-victim",
                    "entity_id": "TCS",
                    "source_domain": "FILING",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-04-01",
                    "statement_basis": "CONSOLIDATED",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/audit/churn-states",
                headers={"X-Test-Tenant": "tenant-attacker"},
                json={
                    "tenant_id": "tenant-victim",
                    "entity_id": "TCS",
                    "engine_name": "gold_decision",
                    "decision_score": 0.7,
                    "recommendation": "BUY",
                    "evaluated_on": "2026-05-01",
                },
            ).status_code
            == 422
        )

        # Whitespace-only path params fail cleanly with 422 rather than hitting DB
        assert (
            client.get(
                "/api/v1/audit/runs/%20%20%20",
                headers={"X-Test-Tenant": "tenant-attacker"},
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/v1/portfolio/%20%20%20/snapshots",
                headers={"X-Test-Tenant": "tenant-attacker"},
            ).status_code
            == 422
        )

    # InMemory ledger isolation & Idempotency-Key scoping across tenants for identical payloads
    shared_audit: list[CalculationAuditRecord] = []
    with InMemoryUnitOfWork(audit_store=shared_audit) as uow:
        rec_a = uow.audit_ledger.record_run(
            CalculationAuditRecord(
                tenant_id="tenant-a",
                engine_name="risk_metrics",
                engine_version="1.0.0",
                config_version="v1",
                input_digest_sha256="a" * 64,
                as_of_date=pytest.importorskip("datetime").date(2026, 5, 1),
                status=AuditRunStatus.SUCCEEDED,
                idempotency_key="shared-key-1",
            )
        )
        rec_b = uow.audit_ledger.record_run(
            CalculationAuditRecord(
                tenant_id="tenant-b",
                engine_name="risk_metrics",
                engine_version="1.0.0",
                config_version="v1",
                input_digest_sha256="b" * 64,
                as_of_date=pytest.importorskip("datetime").date(2026, 5, 1),
                status=AuditRunStatus.SUCCEEDED,
                idempotency_key="shared-key-1",
            )
        )
        uow.commit()

    assert rec_a.audit_id != rec_b.audit_id
    with InMemoryUnitOfWork(audit_store=shared_audit) as uow:
        assert uow.audit_ledger.get_run(tenant_id="tenant-a", audit_id=rec_b.audit_id) is None
        assert uow.audit_ledger.get_run(tenant_id="tenant-b", audit_id=rec_a.audit_id) is None
