"""Tests for standards-based OIDC/JWKS JWT verifier and asymmetric signature security."""

from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import Depends
from fastapi.testclient import TestClient
from jwt import PyJWK, PyJWKClientConnectionError
from pydantic import ValidationError

from src.core.config import Settings
from src.core.security import AuthPrincipal, OidcJwtAuthVerifier, get_current_principal
from src.main import create_app


class _StaticJwkClient:
    """In-memory stand-in for `PyJWKClient` backed by generated test keypairs."""

    def __init__(self, keys_by_kid: dict[str, Any], *, fail_connection: bool = False) -> None:
        self._keys_by_kid = keys_by_kid
        self._fail_connection = fail_connection

    def get_signing_key_from_jwt(self, token: str) -> PyJWK:
        if self._fail_connection:
            raise PyJWKClientConnectionError("JWKS endpoint unreachable")
        header = jwt.get_unverified_header(token)
        kid = header.get("kid")
        if not kid or kid not in self._keys_by_kid:
            raise jwt.PyJWKClientError(f"Unknown key id: {kid!r}")
        return PyJWK(self._keys_by_kid[kid])


def _generate_rsa_and_ec_keys() -> tuple[Any, dict[str, Any], Any, dict[str, Any]]:
    rsa_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(rsa_priv.public_key(), as_dict=True)
    rsa_jwk["kid"] = "rsa-key-1"

    ec_priv = ec.generate_private_key(ec.SECP256R1())
    ec_jwk = jwt.algorithms.ECAlgorithm.to_jwk(ec_priv.public_key(), as_dict=True)
    ec_jwk["kid"] = "ec-key-1"

    return rsa_priv, rsa_jwk, ec_priv, ec_jwk


def test_oidc_config_rejects_symmetric_alg_and_http_jwks_in_production() -> None:
    """Reject insecure symmetric HS256 / alg=none and plain HTTP JWKS in production."""
    with pytest.raises(ValidationError, match="Unsupported or insecure OIDC algorithm"):
        Settings(OIDC_ALGORITHMS=["HS256"])

    with pytest.raises(ValidationError, match="OIDC_JWKS_URL must use https://"):
        Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            AUTH_ENFORCEMENT_MODE="required",
            OIDC_JWKS_URL="http://idp.internal/.well-known/jwks.json",
        )


def test_oidc_verifier_accepts_rs256_es256_and_extracts_tenant_and_scopes() -> None:
    """Valid RS256 and ES256 tokens verify cleanly and populate AuthPrincipal."""
    rsa_priv, rsa_jwk, ec_priv, ec_jwk = _generate_rsa_and_ec_keys()
    verifier = OidcJwtAuthVerifier(
        issuer="https://auth.example.com/",
        audience="wealthvault-api",
        jwk_client=_StaticJwkClient({"rsa-key-1": rsa_jwk, "ec-key-1": ec_jwk}),  # type: ignore[arg-type]
    )
    app = create_app(
        settings_override=Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            AUTH_ENFORCEMENT_MODE="required",
        ),
        auth_verifier=verifier,
    )

    @app.get("/api/v1/_whoami")
    def _whoami(principal: AuthPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
        return {
            "subject": principal.subject,
            "tenant_id": principal.tenant_id,
            "scopes": sorted(principal.scopes),
            "auth_mechanism": principal.auth_mechanism,
        }

    now = int(time.time())
    rsa_token = jwt.encode(
        {
            "sub": "advisor-42",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
            "iat": now,
            "tenant_id": "org-alpha",
            "scope": "portfolio:read financial:analyze",
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    ec_token = jwt.encode(
        {
            "sub": "svc-etl",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
            "iat": now,
            "tenant_id": "org-beta",
            "scp": ["equity:score"],
        },
        ec_priv,
        algorithm="ES256",
        headers={"kid": "ec-key-1"},
    )

    with TestClient(app) as client:
        res_rsa = client.get("/api/v1/_whoami", headers={"Authorization": f"Bearer {rsa_token}"})
        assert res_rsa.status_code == 200
        assert res_rsa.json() == {
            "subject": "advisor-42",
            "tenant_id": "org-alpha",
            "scopes": ["financial:analyze", "portfolio:read"],
            "auth_mechanism": "oidc_jwt",
        }

        res_ec = client.get("/api/v1/_whoami", headers={"Authorization": f"Bearer {ec_token}"})
        assert res_ec.status_code == 200
        assert res_ec.json()["subject"] == "svc-etl"
        assert res_ec.json()["tenant_id"] == "org-beta"
        assert res_ec.json()["scopes"] == ["equity:score"]


def test_oidc_verifier_rejects_expired_wrong_aud_alg_confusion_and_jwks_outage() -> None:
    """Fail closed with 401/WWW-Authenticate on bad tokens and 503 on JWKS outages."""
    rsa_priv, rsa_jwk, _, _ = _generate_rsa_and_ec_keys()
    other_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    verifier = OidcJwtAuthVerifier(
        issuer="https://auth.example.com/",
        audience="wealthvault-api",
        jwk_client=_StaticJwkClient({"rsa-key-1": rsa_jwk}),  # type: ignore[arg-type]
    )
    app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=verifier,
    )

    now = int(time.time())
    expired = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now - 60,
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    wrong_aud = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wrong-audience",
            "exp": now + 300,
        },
        rsa_priv,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    bad_sig = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
        },
        other_priv,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    hs256_confusion = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
        },
        "symmetric-secret-confusion-key-0123456789",
        algorithm="HS256",
        headers={"kid": "rsa-key-1"},
    )

    with TestClient(app) as client:
        for tok in (expired, wrong_aud, bad_sig, hs256_confusion):
            r = client.get("/api/v1/health", headers={"Authorization": f"Bearer {tok}"})
            assert r.status_code == 401
            assert r.headers.get("WWW-Authenticate") == "Bearer"

        # JWKS outage fails closed with 503
        down_verifier = OidcJwtAuthVerifier(
            issuer="https://auth.example.com/",
            audience="wealthvault-api",
            jwk_client=_StaticJwkClient({}, fail_connection=True),  # type: ignore[arg-type]
        )
        down_app = create_app(
            settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
            auth_verifier=down_verifier,
        )
        with TestClient(down_app) as down_client:
            r_down = down_client.get(
                "/api/v1/health",
                headers={"Authorization": f"Bearer {wrong_aud}"},
            )
            assert r_down.status_code == 503


def test_oidc_verifier_clock_skew_nbf_key_rotation_and_claim_guards() -> None:
    """Verify constructor alg whitelist, leeway bounds, future nbf, JWKS key rotation, and claim types."""
    rsa_priv1, rsa_jwk1, _, _ = _generate_rsa_and_ec_keys()
    rsa_priv2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    rsa_jwk2 = jwt.algorithms.RSAAlgorithm.to_jwk(rsa_priv2.public_key(), as_dict=True)
    rsa_jwk2["kid"] = "rsa-key-2"

    # Constructor itself rejects symmetric / none algorithms and invalid leeway
    with pytest.raises(ValueError, match="Disallowed JWT signing algorithm"):
        OidcJwtAuthVerifier(
            issuer="https://auth.example.com/",
            audience="wealthvault-api",
            jwk_client=_StaticJwkClient({"rsa-key-1": rsa_jwk1}),  # type: ignore[arg-type]
            algorithms=("HS256",),
        )
    with pytest.raises(ValueError, match="leeway_seconds"):
        OidcJwtAuthVerifier(
            issuer="https://auth.example.com/",
            audience="wealthvault-api",
            jwk_client=_StaticJwkClient({"rsa-key-1": rsa_jwk1}),  # type: ignore[arg-type]
            leeway_seconds=999,
        )

    class _RotatingJwkClient(_StaticJwkClient):
        def __init__(self) -> None:
            super().__init__({"rsa-key-1": rsa_jwk1})
            self.refreshes = 0

        def get_signing_key_from_jwt(self, token: str) -> PyJWK:
            kid = jwt.get_unverified_header(token).get("kid")
            if kid not in self._keys_by_kid and self.refreshes == 0:
                self.refreshes += 1
                self._keys_by_kid["rsa-key-2"] = rsa_jwk2
            return super().get_signing_key_from_jwt(token)

    now = int(time.time())
    # Token expired by 10s passes under leeway=30, fails under leeway=0
    slightly_expired = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now - 10,
            "tenant_id": "org-a",
        },
        rsa_priv1,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    future_nbf = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 600,
            "nbf": now + 120,
        },
        rsa_priv1,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    bad_tenant_type = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
            "tenant_id": 12345,
        },
        rsa_priv1,
        algorithm="RS256",
        headers={"kid": "rsa-key-1"},
    )
    rotated_token = jwt.encode(
        {
            "sub": "u1",
            "iss": "https://auth.example.com/",
            "aud": "wealthvault-api",
            "exp": now + 300,
            "tenant_id": "org-rotated",
        },
        rsa_priv2,
        algorithm="RS256",
        headers={"kid": "rsa-key-2"},
    )

    strict_app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=OidcJwtAuthVerifier(
            issuer="https://auth.example.com/",
            audience="wealthvault-api",
            jwk_client=_RotatingJwkClient(),  # type: ignore[arg-type]
            leeway_seconds=0,
        ),
    )
    with TestClient(strict_app) as c_strict:
        assert (
            c_strict.get("/api/v1/health", headers={"Authorization": f"Bearer {slightly_expired}"}).status_code
            == 401
        )
        assert (
            c_strict.get("/api/v1/health", headers={"Authorization": f"Bearer {future_nbf}"}).status_code
            == 401
        )
        assert (
            c_strict.get("/api/v1/health", headers={"Authorization": f"Bearer {bad_tenant_type}"}).status_code
            == 401
        )
        assert (
            c_strict.get("/api/v1/health", headers={"Authorization": f"Bearer {rotated_token}"}).status_code
            == 200
        )

    leeway_app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=OidcJwtAuthVerifier(
            issuer="https://auth.example.com/",
            audience="wealthvault-api",
            jwk_client=_StaticJwkClient({"rsa-key-1": rsa_jwk1}),  # type: ignore[arg-type]
            leeway_seconds=30,
        ),
    )
    with TestClient(leeway_app) as c_leeway:
        assert (
            c_leeway.get("/api/v1/health", headers={"Authorization": f"Bearer {slightly_expired}"}).status_code
            == 200
        )
