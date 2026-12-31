"""Tests for production config invariants and read-only deployment preflight CLI."""

from __future__ import annotations

import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from pydantic import ValidationError
import pytest

from src.core.config import Settings
from src.core.preflight import main as preflight_main
from src.core.preflight import run_preflight_checks


def test_settings_reject_blank_oidc_claims() -> None:
    """Reject whitespace-only OIDC claim names."""
    with pytest.raises(ValidationError, match="OIDC_TENANT_CLAIM and OIDC_SCOPE_CLAIM"):
        Settings(OIDC_TENANT_CLAIM="   ")
    with pytest.raises(ValidationError, match="OIDC_TENANT_CLAIM and OIDC_SCOPE_CLAIM"):
        Settings(OIDC_SCOPE_CLAIM="")


def test_preflight_checks_oidc_partial_and_production_posture() -> None:
    """Detect incomplete OIDC configuration and warn cleanly on empty TRUSTED_HOSTS or stateless DB."""
    partial_dev = Settings(
        ENVIRONMENT="development",
        OIDC_ISSUER="https://auth.example.com/",
    )
    rep_partial = run_preflight_checks(partial_dev, check_db=False)
    assert rep_partial.overall_status == "FAIL"
    assert any(c.name == "oidc_configuration" and c.status == "FAIL" for c in rep_partial.checks)

    prod_complete = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://auth.example.com/",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https://auth.example.com/.well-known/jwks.json",
        TRUSTED_HOSTS=["api.wealthvault.example"],
        ALLOWED_ORIGINS=["https://app.wealthvault.example"],
    )
    rep_prod = run_preflight_checks(prod_complete, check_db=False)
    # Only warning is stateless DATABASE_URL unset (no FAIL checks)
    assert rep_prod.is_ready is True
    assert rep_prod.overall_status == "WARN"
    assert any(c.name == "oidc_configuration" and c.status == "PASS" for c in rep_prod.checks)
    assert any(c.name == "trusted_hosts" and c.status == "PASS" for c in rep_prod.checks)


def test_preflight_detects_alembic_head_parity_and_missing_migrations(tmp_path: Path) -> None:
    """Verify preflight fails when schema is behind Alembic head and passes once upgraded."""
    db_url = f"sqlite:///{(tmp_path / 'preflight.db').as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Behind head (empty DB -> current heads == ())
    s = Settings(ENVIRONMENT="staging", DATABASE_URL=db_url)
    behind = run_preflight_checks(s, check_db=True, repo_root=repo_root)
    assert behind.overall_status == "FAIL"
    assert any(c.name == "alembic_migration_head" and c.status == "FAIL" for c in behind.checks)

    # Upgrade only to 0001 -> still fails head check against 0002
    command.upgrade(cfg, "0001_initial_tenant_persistence")
    stale = run_preflight_checks(s, check_db=True, repo_root=repo_root)
    assert stale.overall_status == "FAIL"

    # Upgrade to head -> passes connectivity & head parity cleanly
    command.upgrade(cfg, "head")
    ready = run_preflight_checks(s, check_db=True, repo_root=repo_root)
    assert ready.is_ready is True
    assert any(c.name == "alembic_migration_head" and c.status == "PASS" for c in ready.checks)


def test_preflight_cli_json_and_exit_codes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """Verify python -m src.core.preflight CLI exit codes and JSON output."""
    from src.core.config import get_settings

    get_settings.cache_clear()
    db_url = f"sqlite:///{(tmp_path / 'cli_pf.db').as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    rc_ok = preflight_main(["--json"])
    out_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0
    assert out_ok["overall_status"] == "WARN"  # dev auth_enforcement_mode=disabled emits WARN

    # Unreachable PostgreSQL port triggers non-zero exit code 1
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://bad:bad@127.0.0.1:1/bad?connect_timeout=1",
    )
    get_settings.cache_clear()
    rc_fail = preflight_main(["--json"])
    out_fail = json.loads(capsys.readouterr().out)
    assert rc_fail == 1
    assert out_fail["overall_status"] == "FAIL"
    get_settings.cache_clear()


def test_preflight_oidc_jwks_missing_host_and_gold_onnx_runtime_status() -> None:
    s = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://issuer.example",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https:///missing-host/jwks.json",
        TRUSTED_HOSTS=["api.example.com"],
        ALLOWED_ORIGINS=["https://app.example.com"],
    )
    report = run_preflight_checks(s, check_db=False)
    by_name = {c.name: c for c in report.checks}
    assert by_name["oidc_configuration"].status == "FAIL"
    assert "hostname" in by_name["oidc_configuration"].detail
    assert by_name["gold_onnx_runtime"].status in {"PASS", "WARN"}

    s_bad_issuer = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="http://issuer.example",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https://issuer.example/jwks.json",
        TRUSTED_HOSTS=["api.example.com"],
        ALLOWED_ORIGINS=["https://app.example.com"],
    )
    rep_bad_issuer = run_preflight_checks(s_bad_issuer, check_db=False)
    issuer_check = next(c for c in rep_bad_issuer.checks if c.name == "oidc_configuration")
    assert issuer_check.status == "FAIL"
    assert "OIDC_ISSUER" in issuer_check.detail

    s_port_only = Settings(
        ENVIRONMENT="production",
        DEBUG=False,
        AUTH_ENFORCEMENT_MODE="required",
        OIDC_ISSUER="https://issuer.example",
        OIDC_AUDIENCE="wealthvault-api",
        OIDC_JWKS_URL="https://:443/jwks.json",
        TRUSTED_HOSTS=["api.example.com"],
        ALLOWED_ORIGINS=["https://app.example.com"],
    )
    rep_port_only = run_preflight_checks(s_port_only, check_db=False)
    port_check = next(c for c in rep_port_only.checks if c.name == "oidc_configuration")
    assert port_check.status == "FAIL"
    assert "hostname" in port_check.detail
