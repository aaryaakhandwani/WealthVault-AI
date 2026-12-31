"""Production deployment preflight validator and CLI (`python -m src.core.preflight`).

Performs read-only checks on configuration posture, OIDC/JWKS readiness,
CORS/TrustedHost hardening, PostgreSQL connectivity, and Alembic migration head parity.
Never modifies database schema or fabricates missing infrastructure credentials.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

from alembic.config import Config as AlembicConfig
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from src.core.config import Settings, get_settings
from src.db.session import check_database_health, create_db_engine


@dataclass(frozen=True)
class PreflightCheckItem:
    """Result of one read-only deployment readiness check."""

    name: str
    status: Literal["PASS", "WARN", "FAIL"]
    detail: str
    remediation: Optional[str] = None


@dataclass(frozen=True)
class PreflightReport:
    """Structured aggregate report produced by `run_preflight_checks`."""

    environment: str
    overall_status: Literal["PASS", "WARN", "FAIL"]
    checks: list[PreflightCheckItem]

    @property
    def is_ready(self) -> bool:
        return self.overall_status != "FAIL"


def _resolve_alembic_heads(repo_root: Optional[Path] = None) -> tuple[str, ...]:
    root = repo_root or Path(__file__).resolve().parents[2]
    cfg = AlembicConfig(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "alembic"))
    script = ScriptDirectory.from_config(cfg)
    return tuple(script.get_heads())


def run_preflight_checks(
    settings: Settings,
    *,
    check_db: bool = True,
    repo_root: Optional[Path] = None,
) -> PreflightReport:
    """Evaluate deployment readiness across configuration, auth, network surface, and database."""
    checks: list[PreflightCheckItem] = []

    # 1. Auth & OIDC readiness
    oidc_fields = {
        "OIDC_ISSUER": settings.OIDC_ISSUER,
        "OIDC_AUDIENCE": settings.OIDC_AUDIENCE,
        "OIDC_JWKS_URL": settings.OIDC_JWKS_URL,
    }
    present_oidc = [k for k, v in oidc_fields.items() if v]
    missing_oidc = [k for k, v in oidc_fields.items() if not v]

    if settings.ENVIRONMENT == "production":
        if settings.AUTH_ENFORCEMENT_MODE != "required":
            checks.append(
                PreflightCheckItem(
                    name="auth_enforcement",
                    status="FAIL",
                    detail="AUTH_ENFORCEMENT_MODE is not 'required' in production.",
                    remediation="Set AUTH_ENFORCEMENT_MODE=required.",
                )
            )
        elif missing_oidc:
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="FAIL",
                    detail=f"Production OIDC settings incomplete; missing {missing_oidc}.",
                    remediation="Set OIDC_ISSUER, OIDC_AUDIENCE, and HTTPS OIDC_JWKS_URL (PRQ-01).",
                )
            )
        elif not urlparse(settings.OIDC_JWKS_URL or "").hostname:
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="FAIL",
                    detail="OIDC_JWKS_URL is missing a valid HTTPS hostname.",
                    remediation="Provide a full HTTPS JWKS URL including host (PRQ-01).",
                )
            )
        elif (
            urlparse(settings.OIDC_ISSUER or "").scheme.lower() != "https"
            or not urlparse(settings.OIDC_ISSUER or "").hostname
        ):
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="FAIL",
                    detail="OIDC_ISSUER must be a valid https:// URL with a hostname in production.",
                    remediation="Provide a full HTTPS OIDC_ISSUER URL including host (PRQ-01).",
                )
            )
        else:
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="PASS",
                    detail=(
                        f"AUTH_ENFORCEMENT_MODE=required with complete OIDC config "
                        f"(algs={list(settings.OIDC_ALGORITHMS)}, leeway={settings.OIDC_CLOCK_SKEW_LEEWAY_SECONDS}s)."
                    ),
                )
            )
    else:
        if present_oidc and missing_oidc:
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="FAIL",
                    detail=f"Partial OIDC configuration set ({present_oidc}); missing {missing_oidc}.",
                    remediation="Supply all three OIDC_ISSUER, OIDC_AUDIENCE, OIDC_JWKS_URL or unset all.",
                )
            )
        elif settings.AUTH_ENFORCEMENT_MODE == "required" and missing_oidc:
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="FAIL",
                    detail=f"AUTH_ENFORCEMENT_MODE=required without complete OIDC settings {missing_oidc}.",
                    remediation="Provide OIDC_ISSUER, OIDC_AUDIENCE, OIDC_JWKS_URL.",
                )
            )
        else:
            checks.append(
                PreflightCheckItem(
                    name="oidc_configuration",
                    status="WARN" if settings.AUTH_ENFORCEMENT_MODE == "disabled" else "PASS",
                    detail=f"ENVIRONMENT={settings.ENVIRONMENT}, AUTH_ENFORCEMENT_MODE={settings.AUTH_ENFORCEMENT_MODE}.",
                )
            )

    # 2. HTTP & Docs hardening posture
    if settings.ENVIRONMENT == "production":
        if settings.EXPOSE_API_DOCS_IN_PRODUCTION:
            checks.append(
                PreflightCheckItem(
                    name="api_docs_exposure",
                    status="WARN",
                    detail="EXPOSE_API_DOCS_IN_PRODUCTION=true exposes /docs and /openapi.json.",
                    remediation="Set EXPOSE_API_DOCS_IN_PRODUCTION=false unless internal docs are intended.",
                )
            )
        else:
            checks.append(
                PreflightCheckItem(
                    name="api_docs_exposure",
                    status="PASS",
                    detail="OpenAPI/Swagger docs hidden in production.",
                )
            )

        if not settings.TRUSTED_HOSTS:
            checks.append(
                PreflightCheckItem(
                    name="trusted_hosts",
                    status="WARN",
                    detail="TRUSTED_HOSTS is empty; rely only on upstream reverse proxy Host filtering.",
                    remediation="Set explicit TRUSTED_HOSTS list matching ingress domains.",
                )
            )
        else:
            checks.append(
                PreflightCheckItem(
                    name="trusted_hosts",
                    status="PASS",
                    detail=f"TrustedHostMiddleware pinned to {list(settings.TRUSTED_HOSTS)}.",
                )
            )
    else:
        checks.append(
            PreflightCheckItem(
                name="http_hardening",
                status="PASS",
                detail="Non-production HTTP defaults active.",
            )
        )

    # 3. Database & Alembic head revision checks
    if not settings.DATABASE_URL:
        if settings.ENVIRONMENT == "production":
            checks.append(
                PreflightCheckItem(
                    name="database_configuration",
                    status="WARN",
                    detail="DATABASE_URL unset; service will boot in stateless mode (audit/snapshot DB routes return 503).",
                    remediation="Provision PostgreSQL 15/16 and set DATABASE_URL (PRQ-02).",
                )
            )
        else:
            checks.append(
                PreflightCheckItem(
                    name="database_configuration",
                    status="PASS",
                    detail="DATABASE_URL unset (stateless mode).",
                )
            )
    elif settings.DATABASE_URL:
        try:
            db_url_obj = make_url(settings.DATABASE_URL)
        except ArgumentError:
            checks.append(
                PreflightCheckItem(
                    name="database_configuration",
                    status="FAIL",
                    detail="DATABASE_URL could not be parsed (value redacted).",
                    remediation="Supply a valid SQLAlchemy PostgreSQL URL (postgresql+psycopg://...).",
                )
            )
            db_url_obj = None

        if db_url_obj is not None and settings.ENVIRONMENT == "production":
            if db_url_obj.get_backend_name() == "postgresql":
                raw_sslmode = db_url_obj.query.get("sslmode", "")
                sslmode = (
                    raw_sslmode if isinstance(raw_sslmode, str) else " ".join(raw_sslmode)
                ).strip().lower()
                if sslmode in {"require", "verify-ca", "verify-full"}:
                    checks.append(
                        PreflightCheckItem(
                            name="database_tls",
                            status="PASS",
                            detail=f"PostgreSQL sslmode={sslmode}.",
                        )
                    )
                else:
                    checks.append(
                        PreflightCheckItem(
                            name="database_tls",
                            status="WARN",
                            detail=(
                                f"PostgreSQL sslmode is {sslmode or 'unset'!r} in production; "
                                "encrypted TLS transport is recommended."
                            ),
                            remediation="Add sslmode=require or sslmode=verify-full to DATABASE_URL (PRQ-02).",
                        )
                    )

            total_pool = settings.DATABASE_POOL_SIZE + settings.DATABASE_MAX_OVERFLOW
            if settings.DATABASE_CONNECT_TIMEOUT_SECONDS <= 0:
                checks.append(
                    PreflightCheckItem(
                        name="database_pool_config",
                        status="WARN",
                        detail="DATABASE_CONNECT_TIMEOUT_SECONDS is <= 0 in production.",
                        remediation="Configure a bounded connect timeout (e.g. 10s).",
                    )
                )
            else:
                checks.append(
                    PreflightCheckItem(
                        name="database_pool_config",
                        status="PASS",
                        detail=(
                            f"Pool capacity={total_pool} "
                            f"(size={settings.DATABASE_POOL_SIZE}, overflow={settings.DATABASE_MAX_OVERFLOW}), "
                            f"connect_timeout={settings.DATABASE_CONNECT_TIMEOUT_SECONDS}s, "
                            f"statement_timeout={settings.DATABASE_STATEMENT_TIMEOUT_MS}ms."
                        ),
                    )
                )

            if settings.DATABASE_STATEMENT_TIMEOUT_MS == 0:
                checks.append(
                    PreflightCheckItem(
                        name="database_statement_timeout",
                        status="WARN",
                        detail="DATABASE_STATEMENT_TIMEOUT_MS is 0 (disabled) in production.",
                        remediation="Configure a bounded DATABASE_STATEMENT_TIMEOUT_MS (e.g. 30000 ms) unless managed at DB/pooler level.",
                    )
                )

        if check_db and db_url_obj is not None:
            engine = create_db_engine(
                settings.DATABASE_URL,
                pool_size=settings.DATABASE_POOL_SIZE,
                max_overflow=settings.DATABASE_MAX_OVERFLOW,
                pool_recycle=settings.DATABASE_POOL_RECYCLE_SECONDS,
                pool_timeout=settings.DATABASE_POOL_TIMEOUT_SECONDS,
                connect_timeout_seconds=settings.DATABASE_CONNECT_TIMEOUT_SECONDS,
                statement_timeout_ms=settings.DATABASE_STATEMENT_TIMEOUT_MS,
            )
            try:
                ok, err_name = check_database_health(engine)
                if not ok:
                    checks.append(
                        PreflightCheckItem(
                            name="database_connectivity",
                            status="FAIL",
                            detail=f"Database health probe failed ({err_name}).",
                            remediation="Verify PostgreSQL host, credentials, network/TLS, and service health.",
                        )
                    )
                else:
                    checks.append(
                        PreflightCheckItem(
                            name="database_connectivity",
                            status="PASS",
                            detail="Database SELECT 1 connectivity verified.",
                        )
                    )
                    expected_heads = _resolve_alembic_heads(repo_root=repo_root)
                    try:
                        with engine.connect() as conn:
                            ctx = MigrationContext.configure(conn)
                            current_heads = ctx.get_current_heads()
                    except SQLAlchemyError as exc:
                        checks.append(
                            PreflightCheckItem(
                                name="alembic_migration_head",
                                status="FAIL",
                                detail=f"Failed reading alembic_version ({type(exc).__name__}).",
                                remediation="Run `alembic upgrade head`.",
                            )
                        )
                    else:
                        if set(current_heads) == set(expected_heads) and bool(expected_heads):
                            checks.append(
                                PreflightCheckItem(
                                    name="alembic_migration_head",
                                    status="PASS",
                                    detail=f"Database schema at Alembic head {list(current_heads)}.",
                                )
                            )
                        else:
                            checks.append(
                                PreflightCheckItem(
                                    name="alembic_migration_head",
                                    status="FAIL",
                                    detail=(
                                        f"Database revision mismatch: current={list(current_heads)}, "
                                        f"expected={list(expected_heads)}."
                                    ),
                                    remediation="Run `alembic upgrade head` prior to starting API workers.",
                                )
                            )
            finally:
                engine.dispose()

    # 4. PRQ-04 runtime dependency check (read-only)
    if importlib.util.find_spec("onnxruntime") is None:
        checks.append(
            PreflightCheckItem(
                name="gold_onnx_runtime",
                status="WARN",
                detail="onnxruntime is not installed; Gold LSTM ONNX inference remains gated (PRQ-04).",
                remediation="Install onnxruntime and provision verified .onnx weights + GoldScalerArtifact once PRQ-04 is ready; Block 1 & Block 5 remain explicit caller inputs.",
            )
        )
    else:
        checks.append(
            PreflightCheckItem(
                name="gold_onnx_runtime",
                status="PASS",
                detail="onnxruntime package detected; artifact bundle verification ready once manifest & weights are supplied (PRQ-04).",
            )
        )

    statuses = {c.status for c in checks}
    overall: Literal["PASS", "WARN", "FAIL"] = (
        "FAIL" if "FAIL" in statuses else ("WARN" if "WARN" in statuses else "PASS")
    )
    return PreflightReport(
        environment=settings.ENVIRONMENT,
        overall_status=overall,
        checks=checks,
    )


def main(argv: Optional[list[str]] = None) -> int:
    """CLI entrypoint returning 0 if PASS/WARN, 1 if any FAIL check occurs."""
    parser = argparse.ArgumentParser(
        description="Run read-only WealthVault-AI deployment preflight checks."
    )
    parser.add_argument(
        "--skip-db",
        action="store_true",
        help="Skip live DATABASE_URL connectivity and Alembic head checks.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except Exception as exc:
        err_payload = {
            "overall_status": "FAIL",
            "error": f"Settings validation failed: {exc}",
        }
        print(json.dumps(err_payload, indent=2) if args.json else err_payload["error"])
        return 1

    report = run_preflight_checks(settings, check_db=not args.skip_db)
    if args.json:
        print(
            json.dumps(
                {
                    "environment": report.environment,
                    "overall_status": report.overall_status,
                    "checks": [asdict(c) for c in report.checks],
                },
                indent=2,
            )
        )
    else:
        print(f"WealthVault-AI Preflight ({report.environment}): {report.overall_status}")
        for item in report.checks:
            print(f"  [{item.status}] {item.name}: {item.detail}")
            if item.remediation:
                print(f"         remediation: {item.remediation}")

    return 0 if report.is_ready else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
