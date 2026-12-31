"""Targeted SQLAlchemy repository, cross-tenant isolation, savepoint, idempotency, and migration tests."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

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


def _migrated_session_factory(tmp_path: Path):
    db_file = tmp_path / "repo_isolation.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    return engine, create_session_factory(engine), cfg


def _audit_rec(
    *,
    tenant_id: str,
    digest: str,
    idempotency_key: str | None = None,
    engine_name: str = "risk_metrics",
) -> CalculationAuditRecord:
    return CalculationAuditRecord(
        audit_id=str(uuid4()),
        tenant_id=tenant_id,
        subject_id="NIFTY50",
        request_id="req-1",
        idempotency_key=idempotency_key,
        engine_name=engine_name,
        engine_version="1.0.0",
        config_version="cfg-1",
        input_digest_sha256=digest,
        as_of_date=date(2026, 4, 15),
        status=AuditRunStatus.SUCCEEDED,
        outputs_json={"ok": True},
        recorded_at_utc=datetime(2026, 4, 15, 10, 0, tzinfo=timezone.utc),
    )


def test_cross_tenant_isolation_across_all_four_entities_and_idempotency(tmp_path: Path) -> None:
    engine, session_factory, _ = _migrated_session_factory(tmp_path)
    try:
        digest_a = "a" * 64
        digest_b = "b" * 64
        shared_key = "idem-shared-1"

        run_a = _audit_rec(tenant_id="tenant-a", digest=digest_a, idempotency_key=shared_key)
        run_b = _audit_rec(tenant_id="tenant-b", digest=digest_b, idempotency_key=shared_key)

        snap_a = InputSnapshotRecord(
            snapshot_id=str(uuid4()),
            tenant_id="tenant-a",
            entity_id="TCS",
            source_domain="FILING",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 4, 10),
            statement_basis="CONSOLIDATED",
            restatement_sequence=0,
            payload_digest_sha256=digest_a,
            normalized_payload_json={"rev": 100.0},
            created_at_utc=datetime(2026, 4, 10, 8, 0, tzinfo=timezone.utc),
        )
        churn_a = ChurnStateSnapshot(
            tenant_id="tenant-a",
            entity_id="TCS",
            engine_name="equity_scoring",
            decision_score=0.62,
            recommendation="HOLD",
            evaluated_on=date(2026, 4, 15),
            last_sell_on=date(2026, 3, 1),
        )
        port_a = PortfolioSnapshotRecord(
            portfolio_snapshot_id=str(uuid4()),
            tenant_id="tenant-a",
            portfolio_id="PORT_1",
            snapshot_date=date(2026, 4, 15),
            total_value_inr=100_000.0,
            net_external_flow_inr=0.0,
            target_weights_json={"TCS": 1.0},
            turnover=0.0,
        )

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            saved_a = uow.audit_ledger.record_run(run_a)
            saved_b = uow.audit_ledger.record_run(run_b)
            assert saved_a.audit_id == run_a.audit_id
            assert saved_b.audit_id == run_b.audit_id

            # Same tenant + same key + same digest replays cleanly
            replay_a = uow.audit_ledger.record_run(
                _audit_rec(tenant_id="tenant-a", digest=digest_a, idempotency_key=shared_key)
            )
            assert replay_a.audit_id == run_a.audit_id

            # Same tenant + same key + different digest raises IdempotencyConflictError
            with pytest.raises(IdempotencyConflictError):
                uow.audit_ledger.record_run(
                    _audit_rec(tenant_id="tenant-a", digest=digest_b, idempotency_key=shared_key)
                )

            uow.input_snapshots.save_snapshot(snap_a)
            uow.churn_states.save_state(churn_a)
            uow.portfolio_snapshots.save_portfolio_snapshot(port_a)
            uow.commit()

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            # Tenant B cannot read Tenant A records across all 4 entities
            assert uow.audit_ledger.get_run(tenant_id="tenant-b", audit_id=run_a.audit_id) is None
            assert (
                uow.audit_ledger.list_runs_by_input_digest(tenant_id="tenant-b", digest=digest_a)
                == []
            )
            assert (
                uow.input_snapshots.resolve_point_in_time(
                    tenant_id="tenant-b",
                    entity_id="TCS",
                    source_domain="FILING",
                    period_end=date(2026, 3, 31),
                    statement_basis="CONSOLIDATED",
                    as_of_date=date(2026, 4, 15),
                )
                is None
            )
            assert (
                uow.churn_states.get_latest_state(
                    tenant_id="tenant-b",
                    entity_id="TCS",
                    engine_name="equity_scoring",
                )
                is None
            )
            assert (
                uow.portfolio_snapshots.list_portfolio_snapshots(
                    tenant_id="tenant-b",
                    portfolio_id="PORT_1",
                )
                == []
            )
    finally:
        engine.dispose()


def test_savepoint_recovery_and_pagination_bounds(tmp_path: Path) -> None:
    engine, session_factory, _ = _migrated_session_factory(tmp_path)
    try:
        shared_digest = "c" * 64
        r1 = _audit_rec(tenant_id="tenant-sp", digest=shared_digest, idempotency_key="k1")
        r2 = _audit_rec(tenant_id="tenant-sp", digest=shared_digest, idempotency_key="k2")

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            uow.audit_ledger.record_run(r1)
            # Duplicate snapshot savepoint failure must NOT abort r1 or r2 in same UoW
            snap = InputSnapshotRecord(
                snapshot_id=str(uuid4()),
                tenant_id="tenant-sp",
                entity_id="INFY",
                source_domain="FILING",
                period_end=date(2026, 3, 31),
                available_as_of=date(2026, 4, 10),
                statement_basis="CONSOLIDATED",
                restatement_sequence=0,
                payload_digest_sha256=shared_digest,
                normalized_payload_json={"rev": 50.0},
                created_at_utc=datetime(2026, 4, 10, 9, 0, tzinfo=timezone.utc),
            )
            uow.input_snapshots.save_snapshot(snap)
            dup_snap = InputSnapshotRecord(
                snapshot_id=str(uuid4()),
                tenant_id="tenant-sp",
                entity_id="INFY",
                source_domain="FILING",
                period_end=date(2026, 3, 31),
                available_as_of=date(2026, 4, 10),
                statement_basis="CONSOLIDATED",
                restatement_sequence=0,
                payload_digest_sha256=shared_digest,
                normalized_payload_json={"rev": 99.0},
                created_at_utc=datetime(2026, 4, 10, 9, 1, tzinfo=timezone.utc),
            )
            with pytest.raises(PersistenceValidationError):
                uow.input_snapshots.save_snapshot(dup_snap)

            uow.audit_ledger.record_run(r2)
            uow.commit()

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            page_0 = uow.audit_ledger.list_runs_by_input_digest(
                tenant_id="tenant-sp", digest=shared_digest, limit=1, offset=0
            )
            page_1 = uow.audit_ledger.list_runs_by_input_digest(
                tenant_id="tenant-sp", digest=shared_digest, limit=1, offset=1
            )
            assert len(page_0) == 1 and len(page_1) == 1
            assert page_0[0].audit_id != page_1[0].audit_id
            with pytest.raises(PersistenceValidationError):
                uow.audit_ledger.list_runs_by_input_digest(
                    tenant_id="tenant-sp", digest=shared_digest, limit=0, offset=0
                )
            with pytest.raises(PersistenceValidationError):
                uow.audit_ledger.list_runs_by_input_digest(
                    tenant_id="tenant-sp", digest=shared_digest, limit=10, offset=-1
                )
    finally:
        engine.dispose()


def test_alembic_upgrade_downgrade_roundtrip_baseline_to_head(tmp_path: Path) -> None:
    engine, _, cfg = _migrated_session_factory(tmp_path)
    try:
        tables_head = set(inspect(engine).get_table_names())
        assert {
            "input_snapshots",
            "calculation_audit_runs",
            "churn_state_history",
            "portfolio_snapshots",
        }.issubset(tables_head)

        command.downgrade(cfg, "0001_initial_tenant_persistence")
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert "portfolio_snapshots" in set(insp.get_table_names())
    finally:
        engine.dispose()
