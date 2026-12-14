"""Adversarial production-readiness audit tests for schema parity, API/DB validation, config, and Alembic."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import inspect

from src.core.config import Settings
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    ChurnStateSnapshot,
    InputSnapshotRecord,
    PersistenceValidationError,
    PortfolioSnapshotRecord,
)
from src.core.preflight import run_preflight_checks
from src.core.security import AuthPrincipal
from src.db import create_db_engine
from src.db.models import Base
from src.main import create_app


def test_alembic_head_schema_parity_against_orm_metadata(tmp_path: Path) -> None:
    """Verify Alembic head migrations produce exact tables, columns, indexes, and constraints vs ORM."""
    db_file = tmp_path / "parity.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1

    engine = create_db_engine(db_url)
    try:
        insp = inspect(engine)
        migrated_tables = set(insp.get_table_names())
        orm_tables = set(Base.metadata.tables.keys())
        assert orm_tables <= migrated_tables

        for table_name, table in Base.metadata.tables.items():
            db_cols = {c["name"]: c for c in insp.get_columns(table_name)}
            orm_cols = {c.name: c for c in table.columns}
            assert set(db_cols.keys()) == set(orm_cols.keys()), f"Column mismatch on {table_name}"
            for col_name, orm_col in orm_cols.items():
                assert bool(db_cols[col_name]["nullable"]) == bool(orm_col.nullable), (
                    f"Nullability mismatch on {table_name}.{col_name}"
                )

            pk = insp.get_pk_constraint(table_name)
            expected_pk = [c.name for c in table.primary_key.columns]
            assert pk.get("constrained_columns") == expected_pk

            db_uqs = {
                uq["name"]: tuple(uq["column_names"])
                for uq in insp.get_unique_constraints(table_name)
            }
            orm_uqs = {
                c.name: tuple(col.name for col in c.columns)
                for c in table.constraints
                if c.__class__.__name__ == "UniqueConstraint"
            }
            assert db_uqs == orm_uqs, f"Unique constraint mismatch on {table_name}"

            db_idxs = {idx["name"]: tuple(idx["column_names"]) for idx in insp.get_indexes(table_name)}
            orm_idxs = {
                idx.name: tuple(col.name for col in idx.columns)
                for idx in table.indexes
            }
            for idx_name, idx_cols in orm_idxs.items():
                assert db_idxs.get(idx_name) == idx_cols, (
                    f"Index mismatch on {table_name}.{idx_name}"
                )

            db_cks = {ck["name"] for ck in insp.get_check_constraints(table_name)}
            orm_cks = {
                c.name for c in table.constraints if c.__class__.__name__ == "CheckConstraint"
            }
            assert orm_cks <= db_cks, f"Check constraint mismatch on {table_name}"
    finally:
        engine.dispose()


def test_nul_and_control_characters_fail_cleanly_at_api_and_persistence_boundaries(
    tmp_path: Path,
) -> None:
    """Reject NUL bytes, control chars, and DB-overflow strings cleanly before hitting PostgreSQL."""
    # Direct persistence record invariants aligned with ORM column bounds
    with pytest.raises(PersistenceValidationError, match="control characters"):
        CalculationAuditRecord(
            tenant_id="tenant-a",
            engine_name="risk_metrics",
            engine_version="1.0.0",
            config_version="v1",
            input_digest_sha256="a" * 64,
            as_of_date=date(2026, 6, 1),
            status=AuditRunStatus.SUCCEEDED,
            idempotency_key="bad\x00key",
        )
    with pytest.raises(PersistenceValidationError, match="NUL"):
        CalculationAuditRecord(
            tenant_id="tenant-a",
            engine_name="risk_metrics",
            engine_version="1.0.0",
            config_version="v1",
            input_digest_sha256="a" * 64,
            as_of_date=date(2026, 6, 1),
            status=AuditRunStatus.SUCCEEDED,
            outputs_json={"note": "evil\x00val"},
        )
    with pytest.raises(PersistenceValidationError, match="64-character hexadecimal"):
        CalculationAuditRecord(
            tenant_id="tenant-a",
            engine_name="risk_metrics",
            engine_version="1.0.0",
            config_version="v1",
            input_digest_sha256="not-hex",
            as_of_date=date(2026, 6, 1),
            status=AuditRunStatus.SUCCEEDED,
        )
    with pytest.raises(PersistenceValidationError, match="36 characters"):
        PortfolioSnapshotRecord(
            tenant_id="tenant-a",
            portfolio_id="PORT_1",
            snapshot_date=date(2026, 6, 1),
            total_value_inr=100.0,
            audit_id="x" * 37,
        )
    with pytest.raises(PersistenceValidationError, match="NUL"):
        InputSnapshotRecord(
            tenant_id="tenant-a",
            entity_id="TCS",
            source_domain="FILING",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 4, 20),
            statement_basis="CONSOLIDATED",
            restatement_sequence=0,
            payload_digest_sha256="a" * 64,
            normalized_payload_json={"bad\x00key": 100.0},
        )
    with pytest.raises(PersistenceValidationError, match="control characters"):
        ChurnStateSnapshot(
            tenant_id="tenant-a",
            entity_id="TCS",
            engine_name="equity_scoring",
            decision_score=0.5,
            recommendation="BUY",
            evaluated_on=date(2026, 5, 1),
            subject_id="sub\nj",
        )

    db_file = tmp_path / "boundary.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    class _TenantVerifier:
        async def verify(self, _request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
            return AuthPrincipal(
                subject="audit-user",
                auth_mechanism="oidc_jwt",
                scopes=frozenset(),
                tenant_id="tenant-a",
                is_authenticated=True,
            )

    app = create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            AUTH_ENFORCEMENT_MODE="required",
            DATABASE_URL=db_url,
        ),
        auth_verifier=_TenantVerifier(),
    )
    with TestClient(app) as client:
        assert (
            client.post(
                "/api/v1/audit/input-snapshots",
                json={
                    "entity_id": "TCS",
                    "source_domain": "FILING",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-04-20",
                    "statement_basis": "CONSOLIDATED",
                    "normalized_payload_json": {"note": "bad\x00byte"},
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/audit/churn-states",
                json={
                    "entity_id": "TCS",
                    "engine_name": "equity_scoring",
                    "decision_score": 0.7,
                    "recommendation": "BUY",
                    "evaluated_on": "2026-05-01",
                    "audit_id": "   ",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/portfolio/snapshots",
                json={
                    "portfolio_id": "P1",
                    "snapshot_date": "2026-05-01",
                    "total_value_inr": 100.0,
                    "target_weights_json": {"A ": 0.5, "A": 0.5},
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/v1/risk/metrics",
                headers={"Idempotency-Key": "bad\x00key"},
                json={"prices": [100.0, 102.0, 101.0]},
            ).status_code
            == 422
        )
        assert (
            client.get(
                "/api/v1/audit/input-snapshots/resolve",
                params={
                    "entity_id": "TCS\x00",
                    "source_domain": "FILING",
                    "period_end": "2026-03-31",
                    "statement_basis": "CONSOLIDATED",
                    "as_of_date": "2026-05-01",
                },
            ).status_code
            == 422
        )


def test_production_config_rejects_partial_oidc_and_control_characters() -> None:
    """create_app fails closed on partial OIDC settings and Settings rejects control characters."""
    partial_settings = Settings(
        ENVIRONMENT="development",
        OIDC_ISSUER="https://auth.example.com/",
    )
    # Non-production retains preflight visibility for partial OIDC
    rep = run_preflight_checks(partial_settings, check_db=False)
    assert rep.overall_status == "FAIL"

    # Booting create_app without explicit auth_verifier rejects partial OIDC rather than silently disabling auth
    with pytest.raises(ValueError, match="Incomplete OIDC configuration"):
        create_app(settings_override=partial_settings)

    with pytest.raises(ValidationError, match="control characters"):
        Settings(ALLOWED_ORIGINS=["https://app.example.com\n"])
    with pytest.raises(ValidationError, match="control characters"):
        Settings(TRUSTED_HOSTS=["api.example.com\x00"])


def test_alembic_online_migration_disposes_engine_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify alembic/env.py disposes its temporary Engine even when migration fails."""
    import importlib.util

    disposed = {"called": False}

    class _DummyConn:
        def __enter__(self):  # type: ignore[no-untyped-def]
            return self

        def __exit__(self, *args):  # type: ignore[no-untyped-def]
            return None

    class _DummyEngine:
        def connect(self) -> _DummyConn:
            return _DummyConn()

        def dispose(self) -> None:
            disposed["called"] = True

    class _BoomError(RuntimeError):
        pass

    dummy_alembic_ctx = SimpleNamespace(
        config=SimpleNamespace(
            config_file_name=None,
            attributes={},
            config_ini_section="alembic",
            get_main_option=lambda _k: "sqlite:///:memory:",
            get_section=lambda _s, default=None: default or {},
        ),
        is_offline_mode=lambda: False,
        configure=lambda **_kwargs: None,
        begin_transaction=lambda: _DummyConn(),
        run_migrations=lambda: (_ for _ in ()).throw(_BoomError("boom")),
    )

    import alembic.context as real_ctx
    import sqlalchemy

    monkeypatch.setattr(real_ctx, "config", dummy_alembic_ctx.config, raising=False)
    monkeypatch.setattr(real_ctx, "is_offline_mode", dummy_alembic_ctx.is_offline_mode, raising=False)
    monkeypatch.setattr(real_ctx, "configure", dummy_alembic_ctx.configure, raising=False)
    monkeypatch.setattr(real_ctx, "begin_transaction", dummy_alembic_ctx.begin_transaction, raising=False)
    monkeypatch.setattr(real_ctx, "run_migrations", dummy_alembic_ctx.run_migrations, raising=False)
    monkeypatch.setattr(sqlalchemy, "engine_from_config", lambda *_a, **_kw: _DummyEngine())

    env_path = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("alembic_env_disposal_test", env_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    with pytest.raises(_BoomError):
        spec.loader.exec_module(mod)
    assert disposed["called"] is True
