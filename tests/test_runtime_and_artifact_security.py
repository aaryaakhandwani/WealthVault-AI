"""Security, runtime hardening, preflight secret-redaction, Gold artifact, and route-inventory tests."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from src.core.config import Settings
from src.core.logging_config import JsonLogFormatter
from src.core.preflight import run_preflight_checks
from src.core.security import AuthenticationRequiredError
from src.main import create_app
from src.recommendations.artifacts import (
    ArtifactNotAvailableError,
    ArtifactValidationError,
    GoldModelArtifactManifest,
    GoldScalerArtifact,
    verify_gold_artifact_bundle,
)

# Machine-readable proposal-only route inventory (NOT live scope strings; owner decision required).
ROUTE_POLICY_PROPOSAL_INVENTORY: dict[tuple[str, str], str] = {
    ("GET", "/health"): "public",
    ("GET", "/ready"): "public",
    ("GET", "/api/v1/health"): "read",
    ("GET", "/api/v1/ready"): "read",
    ("GET", "/api/v1/audit/runs"): "audit-read",
    ("GET", "/api/v1/audit/runs/{audit_id}"): "audit-read",
    ("POST", "/api/v1/audit/input-snapshots"): "audit-write",
    ("GET", "/api/v1/audit/input-snapshots/resolve"): "audit-read",
    ("POST", "/api/v1/audit/churn-states"): "audit-write",
    ("GET", "/api/v1/audit/churn-states/latest"): "audit-read",
    ("POST", "/api/v1/financial/analyze"): "compute",
    ("POST", "/api/v1/financial/equity/score"): "compute",
    ("POST", "/api/v1/financial/health-score"): "compute",
    ("POST", "/api/v1/liquidation/plan"): "compute",
    ("GET", "/api/v1/liquidation/calibration-diagnostics"): "read-admin",
    ("POST", "/api/v1/portfolio/analyze"): "compute",
    ("POST", "/api/v1/portfolio/mutual-funds/evaluate"): "compute",
    ("POST", "/api/v1/portfolio/rebalance-proposal"): "compute",
    ("POST", "/api/v1/portfolio/snapshots"): "write",
    ("GET", "/api/v1/portfolio/{portfolio_id}/snapshots"): "read",
    ("POST", "/api/v1/recommendations/gold"): "compute",
    ("POST", "/api/v1/risk/metrics"): "compute",
    ("POST", "/api/v1/risk/regime"): "compute",
    ("POST", "/api/v1/risk/stress"): "compute",
}


def test_machine_readable_route_inventory_and_fail_closed_auth() -> None:
    class _RejectAll:
        async def verify(self, request):  # type: ignore[no-untyped-def]
            raise AuthenticationRequiredError("Missing Authorization Bearer header.")

    app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=_RejectAll(),
    )
    discovered: set[tuple[str, str]] = set()
    for path, ops in app.openapi()["paths"].items():
        for method in ops:
            discovered.add((method.upper(), path))

    assert discovered == set(ROUTE_POLICY_PROPOSAL_INVENTORY.keys())

    with TestClient(app) as client:
        for (method, path), category in ROUTE_POLICY_PROPOSAL_INVENTORY.items():
            sample_path = path.replace("{audit_id}", "00000000-0000-0000-0000-000000000000").replace(
                "{portfolio_id}", "PORT_1"
            )
            res = client.request(method, sample_path, json={} if method == "POST" else None)
            if category == "public":
                assert res.status_code == 200
            else:
                assert res.status_code == 401
                assert res.headers.get("cache-control") == "no-store"
                assert res.headers.get("x-content-type-options") == "nosniff"
                assert res.headers.get("x-frame-options") == "DENY"
                assert res.headers.get("referrer-policy") == "no-referrer"


def test_dockerfile_non_root_healthcheck_and_json_log_secret_redaction() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    dockerfile = (repo_root / "Dockerfile").read_text(encoding="utf-8")
    assert "USER appuser" in dockerfile
    assert "HEALTHCHECK" in dockerfile and "/ready" in dockerfile
    assert "--no-server-header" in dockerfile

    formatter = JsonLogFormatter()
    record = logging.LogRecord(
        name="wealthvault.api",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="request_done",
        args=(),
        exc_info=None,
    )
    record.request_id = "req-123"
    record.authorization = "Bearer TOP_SECRET_JWT"
    record.database_url = "postgresql+psycopg://user:SUPER_SECRET_PW@db/app"
    record.password = "SUPER_SECRET_PW"
    serialized = formatter.format(record)
    parsed = json.loads(serialized)
    assert parsed["request_id"] == "req-123"
    assert "TOP_SECRET_JWT" not in serialized
    assert "SUPER_SECRET_PW" not in serialized


def test_preflight_db_tls_pool_config_and_secret_redaction() -> None:
    sentinel = "s3cr3t_pw_sentinel_99"
    s_no_tls = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://issuer.example",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https://issuer.example/.well-known/jwks.json",
        TRUSTED_HOSTS=["api.example.com"],
        ALLOWED_ORIGINS=["https://app.example.com"],
        DATABASE_URL=f"postgresql+psycopg://wv:{sentinel}@db.internal:5432/wealthvault",
    )
    rep_no_tls = run_preflight_checks(s_no_tls, check_db=False)
    by_name = {c.name: c for c in rep_no_tls.checks}
    assert by_name["database_tls"].status == "WARN"
    assert by_name["database_pool_config"].status == "PASS"
    assert sentinel not in json.dumps([c.__dict__ for c in rep_no_tls.checks])

    s_tls = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://issuer.example",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https://issuer.example/.well-known/jwks.json",
        TRUSTED_HOSTS=["api.example.com"],
        ALLOWED_ORIGINS=["https://app.example.com"],
        DATABASE_URL=f"postgresql+psycopg://wv:{sentinel}@db.internal:5432/wealthvault?sslmode=verify-full",
    )
    rep_tls = run_preflight_checks(s_tls, check_db=False)
    assert {c.name: c for c in rep_tls.checks}["database_tls"].status == "PASS"
    assert sentinel not in json.dumps([c.__dict__ for c in rep_tls.checks])

    # Malformed DATABASE_URL fails safely with zero secret leak
    s_bad_url = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://issuer.example",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https://issuer.example/.well-known/jwks.json",
        TRUSTED_HOSTS=["api.example.com"],
        ALLOWED_ORIGINS=["https://app.example.com"],
        DATABASE_URL=f"not-a-valid-url/{sentinel}",
    )
    rep_bad = run_preflight_checks(s_bad_url, check_db=False)
    assert {c.name: c for c in rep_bad.checks}["database_configuration"].status == "FAIL"
    assert sentinel not in json.dumps([c.__dict__ for c in rep_bad.checks])


def test_gold_artifact_verifier_tamper_traversal_and_symlink_safety(tmp_path: Path) -> None:
    names = tuple(f"f{i}" for i in range(19))
    scaler = GoldScalerArtifact(
        feature_names=names,
        data_min=tuple(0.0 for _ in range(19)),
        data_max=tuple(1.0 for _ in range(19)),
    )
    base_dir = tmp_path / "models"
    base_dir.mkdir()
    artifact_bytes = b"dummy-non-executable-test-bytes"
    model_file = base_dir / "gold.onnx"
    model_file.write_bytes(artifact_bytes)
    valid_sha = hashlib.sha256(artifact_bytes).hexdigest()

    manifest = GoldModelArtifactManifest(
        model_id="gold-lstm",
        model_version="1.0.0",
        onnx_relative_path="gold.onnx",
        onnx_sha256=valid_sha,
        scaler=scaler,
    )

    # Valid hash succeeds when runtime check disabled, fails closed when required
    assert verify_gold_artifact_bundle(manifest, allowed_base_dir=base_dir, require_onnxruntime=False) == model_file.resolve()
    with pytest.raises(ArtifactNotAvailableError, match="onnxruntime"):
        verify_gold_artifact_bundle(manifest, allowed_base_dir=base_dir, require_onnxruntime=True)

    # Tampered hash fails closed
    bad_manifest = manifest.model_copy(update={"onnx_sha256": "0" * 64})
    with pytest.raises(ArtifactValidationError, match="SHA-256 mismatch"):
        verify_gold_artifact_bundle(bad_manifest, allowed_base_dir=base_dir, require_onnxruntime=False)

    # Missing base dir fails closed
    with pytest.raises(ArtifactNotAvailableError, match="does not exist"):
        verify_gold_artifact_bundle(manifest, allowed_base_dir=tmp_path / "missing", require_onnxruntime=False)

    # Directory target masquerading as .onnx fails closed
    dir_model = base_dir / "dir.onnx"
    dir_model.mkdir()
    dir_manifest = manifest.model_copy(update={"onnx_relative_path": "dir.onnx"})
    with pytest.raises(ArtifactNotAvailableError, match="not found"):
        verify_gold_artifact_bundle(dir_manifest, allowed_base_dir=base_dir, require_onnxruntime=False)

    # Malformed scaler bounds rejected
    with pytest.raises(ValidationError, match="data_max > data_min"):
        GoldScalerArtifact(feature_names=("f0",), data_min=(1.0,), data_max=(1.0,))
    with pytest.raises(ValidationError, match="Duplicate feature name"):
        GoldScalerArtifact(feature_names=("f0", "f0"), data_min=(0.0, 0.0), data_max=(1.0, 1.0))

    # Symlink escaping allowed_base_dir (skipped cleanly when OS denies symlink privilege)
    outside = tmp_path / "outside.onnx"
    outside.write_bytes(artifact_bytes)
    link_path = base_dir / "escape.onnx"
    try:
        link_path.symlink_to(outside)
    except OSError:
        pytest.skip("OS does not grant symlink creation privilege in this environment.")
    sym_manifest = manifest.model_copy(update={"onnx_relative_path": "escape.onnx"})
    with pytest.raises(ArtifactValidationError, match="escapes allowed_base_dir"):
        verify_gold_artifact_bundle(sym_manifest, allowed_base_dir=base_dir, require_onnxruntime=False)


def test_create_app_disposes_internal_engine_on_startup_failure(monkeypatch) -> None:
    import src.main as main_mod

    disposed = {"called": False}

    class _FakeEngine:
        def dispose(self) -> None:
            disposed["called"] = True

    monkeypatch.setattr(main_mod, "create_db_engine", lambda *a, **kw: _FakeEngine())

    def _boom(_engine):  # type: ignore[no-untyped-def]
        raise RuntimeError("session factory init failed")

    monkeypatch.setattr(main_mod, "create_session_factory", _boom)
    with pytest.raises(RuntimeError, match="session factory init failed"):
        create_app(settings_override=Settings(DATABASE_URL="sqlite:///:memory:"))
    assert disposed["called"] is True
