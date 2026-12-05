"""SQLAlchemy 2.x repository, tenant isolation, idempotency, Alembic rollback, and DB readiness tests."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import inspect

from src.core.config import Settings
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    ChurnStateSnapshot,
    IdempotencyConflictError,
    InputSnapshotRecord,
    PersistenceValidationError,
    PortfolioSnapshotRecord,
)
from src.db import SqlAlchemyUnitOfWork, create_db_engine, create_session_factory
from src.main import create_app


def _make_alembic_config(db_url: str) -> Config:
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_production_config_rejects_sqlite_database_url() -> None:
    """Production must require PostgreSQL, never SQLite."""
    with pytest.raises(ValidationError, match="SQLite DATABASE_URL is not permitted in production"):
        Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            AUTH_ENFORCEMENT_MODE="required",
            DATABASE_URL="sqlite:///./prod.db",
        )


def test_alembic_upgrade_downgrade_roundtrip_and_sqlalchemy_tenant_isolation(
    tmp_path: Path,
) -> None:
    """Verify Alembic upgrade -> downgrade -> upgrade and strict tenant isolation + idempotency."""
    db_file = tmp_path / "test_persistence.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    cfg = _make_alembic_config(db_url)

    # 1. Test upgrade head (0002) -> verify tables & CHECK constraints -> downgrade 0001 -> downgrade base -> upgrade head
    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    inspector = inspect(engine)
    expected_tables = {
        "input_snapshots",
        "calculation_audit_runs",
        "churn_state_history",
        "portfolio_snapshots",
    }
    assert expected_tables.issubset(set(inspector.get_table_names()))

    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO input_snapshots "
                    "(snapshot_id, tenant_id, entity_id, source_domain, period_end, available_as_of, "
                    "statement_basis, restatement_sequence, payload_digest_sha256, normalized_payload_json, created_at_utc) "
                    "VALUES ('bad-1', 't1', 'E1', 'financial', '2026-06-30', '2026-05-01', 'CONSOLIDATED', 0, 'x', '{}', '2026-06-30T00:00:00Z')"
                )
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO portfolio_snapshots "
                    "(portfolio_snapshot_id, tenant_id, portfolio_id, snapshot_date, total_value_inr, target_weights_json) "
                    "VALUES ('bad-p1', 't1', 'P1', '2026-06-30', -10.0, '{}')"
                )
            )

    command.downgrade(cfg, "0001_initial_tenant_persistence")
    command.downgrade(cfg, "base")
    inspector_after_down = inspect(engine)
    assert expected_tables.isdisjoint(set(inspector_after_down.get_table_names()))

    command.upgrade(cfg, "head")

    session_factory = create_session_factory(engine)

    # 2. Verify rollback discards uncommitted writes
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        uow.audit_ledger.record_run(
            CalculationAuditRecord(
                tenant_id="tenant-alpha",
                engine_name="equity_scoring",
                engine_version="1.0.0",
                config_version="cfg-v1",
                input_digest_sha256="1" * 64,
                as_of_date=date(2026, 6, 30),
                status=AuditRunStatus.SUCCEEDED,
            )
        )
        # No commit -> rolled back cleanly

    with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert (
            uow.audit_ledger.list_runs_by_input_digest(
                tenant_id="tenant-alpha", digest="1" * 64
            )
            == []
        )

    # 3. Verify committed writes, tenant isolation across all 4 tables, and idempotency
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        rec = uow.audit_ledger.record_run(
            CalculationAuditRecord(
                audit_id="audit-a-1",
                tenant_id="tenant-alpha",
                subject_id="user-a",
                engine_name="equity_scoring",
                engine_version="1.0.0",
                config_version="cfg-v1",
                input_digest_sha256="a" * 64,
                as_of_date=date(2026, 6, 30),
                status=AuditRunStatus.SUCCEEDED,
                idempotency_key="req-key-1",
                outputs_json={"decision_score": 0.85},
            )
        )
        # Re-recording with same idempotency key & identical digest returns existing row safely
        dup = uow.audit_ledger.record_run(
            CalculationAuditRecord(
                audit_id="audit-a-duplicate",
                tenant_id="tenant-alpha",
                engine_name="equity_scoring",
                engine_version="1.0.0",
                config_version="cfg-v1",
                input_digest_sha256="a" * 64,
                as_of_date=date(2026, 6, 30),
                status=AuditRunStatus.SUCCEEDED,
                idempotency_key="req-key-1",
            )
        )
        assert dup.audit_id == rec.audit_id

        uow.churn_states.save_state(
            ChurnStateSnapshot(
                tenant_id="tenant-alpha",
                entity_id="TCS",
                engine_name="equity_scoring",
                decision_score=0.85,
                recommendation="BUY",
                evaluated_on=date(2026, 6, 30),
                audit_id=rec.audit_id,
            )
        )
        uow.input_snapshots.save_snapshot(
            InputSnapshotRecord(
                tenant_id="tenant-alpha",
                entity_id="TCS",
                source_domain="financial_statement",
                period_end=date(2026, 3, 31),
                available_as_of=date(2026, 5, 1),
                statement_basis="CONSOLIDATED",
                restatement_sequence=0,
                payload_digest_sha256="b" * 64,
                normalized_payload_json={"revenue": 250000.0},
            )
        )
        uow.portfolio_snapshots.save_portfolio_snapshot(
            PortfolioSnapshotRecord(
                tenant_id="tenant-alpha",
                portfolio_id="PORT-1",
                snapshot_date=date(2026, 6, 30),
                total_value_inr=1000000.0,
                target_weights_json={"TCS": 0.6, "GLD": 0.4},
                turnover=0.12,
                audit_id=rec.audit_id,
            )
        )
        uow.commit()

    with SqlAlchemyUnitOfWork(session_factory) as uow:
        # Tenant alpha reads succeed
        assert uow.audit_ledger.get_run(tenant_id="tenant-alpha", audit_id="audit-a-1") is not None
        assert (
            uow.churn_states.get_latest_state(
                tenant_id="tenant-alpha",
                entity_id="TCS",
                engine_name="equity_scoring",
                as_of_date=date(2026, 6, 30),
            )
            is not None
        )
        assert (
            uow.input_snapshots.resolve_point_in_time(
                tenant_id="tenant-alpha",
                entity_id="TCS",
                source_domain="financial_statement",
                period_end=date(2026, 3, 31),
                statement_basis="CONSOLIDATED",
                as_of_date=date(2026, 6, 30),
            )
            is not None
        )
        assert (
            len(
                uow.portfolio_snapshots.list_portfolio_snapshots(
                    tenant_id="tenant-alpha", portfolio_id="PORT-1"
                )
            )
            == 1
        )

        # Tenant beta MUST NOT see any tenant-alpha data across ANY repository
        assert uow.audit_ledger.get_run(tenant_id="tenant-beta", audit_id="audit-a-1") is None
        assert (
            uow.audit_ledger.list_runs_by_input_digest(
                tenant_id="tenant-beta", digest="a" * 64
            )
            == []
        )
        assert (
            uow.churn_states.get_latest_state(
                tenant_id="tenant-beta",
                entity_id="TCS",
                engine_name="equity_scoring",
            )
            is None
        )
        assert (
            uow.input_snapshots.resolve_point_in_time(
                tenant_id="tenant-beta",
                entity_id="TCS",
                source_domain="financial_statement",
                period_end=date(2026, 3, 31),
                statement_basis="CONSOLIDATED",
                as_of_date=date(2026, 6, 30),
            )
            is None
        )
        assert (
            uow.portfolio_snapshots.list_portfolio_snapshots(
                tenant_id="tenant-beta", portfolio_id="PORT-1"
            )
            == []
        )

        # Reusing same idempotency_key with different input digest fails with IdempotencyConflictError
        with pytest.raises(IdempotencyConflictError):
            uow.audit_ledger.record_run(
                CalculationAuditRecord(
                    tenant_id="tenant-alpha",
                    engine_name="equity_scoring",
                    engine_version="1.0.0",
                    config_version="cfg-v1",
                    input_digest_sha256="c" * 64,
                    as_of_date=date(2026, 6, 30),
                    status=AuditRunStatus.SUCCEEDED,
                    idempotency_key="req-key-1",
                )
            )

        with pytest.raises(PersistenceValidationError):
            uow.audit_ledger.get_run(tenant_id="  ", audit_id="audit-a-1")

    engine.dispose()


def test_readiness_endpoint_reports_database_health_and_fails_closed_when_unavailable(
    tmp_path: Path,
) -> None:
    """/ready returns 200 database='ok' when reachable and 503 database='unavailable' when unreachable."""
    db_url = f"sqlite:///{(tmp_path / 'ready_check.db').as_posix()}"
    ok_app = create_app(settings_override=Settings(DATABASE_URL=db_url))
    with TestClient(ok_app) as client:
        r = client.get("/ready")
        assert r.status_code == 200
        assert r.json()["database"] == "ok"
        assert r.json()["status"] == "ready"
    ok_app.state.db_engine.dispose()

    # Point at an unreachable DB port with connect_timeout=1 to verify 503 degraded probe
    bad_engine = create_db_engine("postgresql+psycopg://bad:bad@127.0.0.1:1/bad?connect_timeout=1")
    bad_app = create_app(settings_override=Settings(), db_engine=bad_engine)
    with TestClient(bad_app) as bad_client:
        r_bad = bad_client.get("/ready")
        assert r_bad.status_code == 503
        assert r_bad.json()["status"] == "degraded"
        assert r_bad.json()["database"] == "unavailable"
    bad_engine.dispose()


def test_savepoint_duplicate_snapshot_and_idempotency_keep_session_healthy(
    tmp_path: Path,
) -> None:
    """Savepoints isolate IntegrityError so outer UoW commits subsequent valid writes cleanly."""
    from src.db import Base

    db_url = f"sqlite:///{(tmp_path / 'savepoint.db').as_posix()}"
    engine = create_db_engine(db_url)
    Base.metadata.create_all(engine)
    session_factory = create_session_factory(engine)

    with SqlAlchemyUnitOfWork(session_factory) as uow:
        snap1 = InputSnapshotRecord(
            tenant_id="tenant-sp",
            entity_id="INFY",
            source_domain="financial_statement",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 4, 20),
            statement_basis="CONSOLIDATED",
            restatement_sequence=0,
            payload_digest_sha256="1" * 64,
            normalized_payload_json={"rev": 100.0},
        )
        uow.input_snapshots.save_snapshot(snap1)
        with pytest.raises(PersistenceValidationError, match="Duplicate immutable input snapshot"):
            uow.input_snapshots.save_snapshot(snap1)

        # Outer session must still accept and commit new writes cleanly after caught savepoint rollback
        snap2 = InputSnapshotRecord(
            tenant_id="tenant-sp",
            entity_id="INFY",
            source_domain="financial_statement",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 5, 10),
            statement_basis="CONSOLIDATED",
            restatement_sequence=1,
            payload_digest_sha256="2" * 64,
            normalized_payload_json={"rev": 105.0},
        )
        uow.input_snapshots.save_snapshot(snap2)
        uow.commit()

    with SqlAlchemyUnitOfWork(session_factory) as verify_uow:
        resolved = verify_uow.input_snapshots.resolve_point_in_time(
            tenant_id="tenant-sp",
            entity_id="INFY",
            source_domain="financial_statement",
            period_end=date(2026, 3, 31),
            statement_basis="CONSOLIDATED",
            as_of_date=date(2026, 6, 30),
        )
        assert resolved is not None
        assert resolved.restatement_sequence == 1

    engine.dispose()
