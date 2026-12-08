"""Adversarial persistence, cross-backend parity, savepoint rollback, and race tests."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest

from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    ChurnStateSnapshot,
    IdempotencyConflictError,
    InMemoryUnitOfWork,
    InputSnapshotRecord,
    PersistenceValidationError,
    PortfolioSnapshotRecord,
)
from src.db import SqlAlchemyUnitOfWork, create_db_engine, create_session_factory


def _setup_sqlite_uow_factory(tmp_path: Path):  # type: ignore[no-untyped-def]
    db_file = tmp_path / "integrity_audit.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    return engine, create_session_factory(engine)


def test_cross_backend_parity_for_churn_upsert_and_rollback(tmp_path: Path) -> None:
    """InMemoryUnitOfWork and SqlAlchemyUnitOfWork must behave identically on upserts & rollbacks."""
    engine, session_factory = _setup_sqlite_uow_factory(tmp_path)
    churn_store: list[ChurnStateSnapshot] = []
    try:
        # 1. Both backends overwrite matching (tenant, entity, engine, evaluated_on) key cleanly
        first = ChurnStateSnapshot(
            tenant_id="tenant-x",
            entity_id="TCS",
            engine_name="equity_scoring",
            decision_score=0.55,
            recommendation="HOLD",
            evaluated_on=date(2026, 6, 1),
        )
        updated = ChurnStateSnapshot(
            tenant_id="tenant-x",
            entity_id="TCS",
            engine_name="equity_scoring",
            decision_score=0.88,
            recommendation="STRONG_BUY",
            evaluated_on=date(2026, 6, 1),
        )

        with InMemoryUnitOfWork(churn_store=churn_store) as mem_uow:
            mem_uow.churn_states.save_state(first)
            mem_uow.churn_states.save_state(updated)
            assert mem_uow.churn_states.get_latest_state(
                tenant_id="tenant-x", entity_id="TCS", engine_name="equity_scoring"
            ) == updated
            mem_uow.commit()

        with SqlAlchemyUnitOfWork(session_factory) as sql_uow:
            sql_uow.churn_states.save_state(first)
            sql_uow.churn_states.save_state(updated)
            sql_uow.commit()

        # Re-upsert across separate transactions must update in place and retain only 1 row
        final_state = ChurnStateSnapshot(
            tenant_id="tenant-x",
            entity_id="TCS",
            engine_name="equity_scoring",
            decision_score=0.22,
            recommendation="SELL",
            evaluated_on=date(2026, 6, 1),
            last_sell_on=date(2026, 6, 1),
        )
        with InMemoryUnitOfWork(churn_store=churn_store) as mem_uow:
            mem_uow.churn_states.save_state(final_state)
            mem_uow.commit()
        assert len(churn_store) == 1
        assert churn_store[0] == final_state

        with SqlAlchemyUnitOfWork(session_factory) as sql_uow:
            sql_uow.churn_states.save_state(final_state)
            sql_uow.commit()
        with SqlAlchemyUnitOfWork(session_factory) as sql_uow:
            assert (
                sql_uow.churn_states.get_latest_state(
                    tenant_id="tenant-x", entity_id="TCS", engine_name="equity_scoring"
                )
                == final_state
            )

        # 2. Failed transaction after staging writes leaves committed state intact (no partial commit)
        reverted = ChurnStateSnapshot(
            tenant_id="tenant-x",
            entity_id="TCS",
            engine_name="equity_scoring",
            decision_score=0.99,
            recommendation="BUY",
            evaluated_on=date(2026, 6, 1),
        )
        with pytest.raises(RuntimeError, match="boom"):
            with InMemoryUnitOfWork(churn_store=churn_store) as mem_uow:
                mem_uow.churn_states.save_state(reverted)
                raise RuntimeError("boom")
        assert churn_store[0] == final_state

        with pytest.raises(RuntimeError, match="boom"):
            with SqlAlchemyUnitOfWork(session_factory) as sql_uow:
                sql_uow.churn_states.save_state(reverted)
                raise RuntimeError("boom")
        with SqlAlchemyUnitOfWork(session_factory) as sql_uow:
            assert (
                sql_uow.churn_states.get_latest_state(
                    tenant_id="tenant-x", entity_id="TCS", engine_name="equity_scoring"
                )
                == final_state
            )
    finally:
        engine.dispose()


def test_dataclass_domain_and_in_memory_primary_key_constraints_match_sql(
    tmp_path: Path,
) -> None:
    """Dataclass validation and InMemory PK/unique guards match SQLite/Postgres constraints."""
    with pytest.raises(PersistenceValidationError, match="negative"):
        PortfolioSnapshotRecord(
            tenant_id="t1",
            portfolio_id="P1",
            snapshot_date=date(2026, 6, 1),
            total_value_inr=-10.0,
        )

    with pytest.raises(PersistenceValidationError, match="last_sell_on"):
        ChurnStateSnapshot(
            tenant_id="t1",
            entity_id="TCS",
            engine_name="gold_decision",
            decision_score=0.7,
            recommendation="BUY",
            evaluated_on=date(2026, 6, 1),
            last_sell_on=date(2026, 6, 2),
        )

    with pytest.raises(PersistenceValidationError, match="finite"):
        ChurnStateSnapshot(
            tenant_id="t1",
            entity_id="TCS",
            engine_name="gold_decision",
            decision_score=float("nan"),
            recommendation="BUY",
            evaluated_on=date(2026, 6, 1),
        )

    with pytest.raises(PersistenceValidationError, match="restatement_sequence"):
        InputSnapshotRecord(
            tenant_id="t1",
            entity_id="TCS",
            source_domain="FILING",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 4, 1),
            statement_basis="CONSOLIDATED",
            restatement_sequence=-1,
            payload_digest_sha256="a" * 64,
        )

    # Duplicate PK checks on InMemory repositories match SqlAlchemyIntegrityError behavior
    engine, session_factory = _setup_sqlite_uow_factory(tmp_path)
    try:
        fixed_audit_id = "fixed-audit-pk-1"
        fixed_port_id = "fixed-port-pk-1"
        a1 = CalculationAuditRecord(
            audit_id=fixed_audit_id,
            tenant_id="t1",
            engine_name="risk_metrics",
            engine_version="1.0.0",
            config_version="v1",
            input_digest_sha256="a" * 64,
            as_of_date=date(2026, 6, 1),
            status=AuditRunStatus.SUCCEEDED,
        )
        p1 = PortfolioSnapshotRecord(
            portfolio_snapshot_id=fixed_port_id,
            tenant_id="t1",
            portfolio_id="P1",
            snapshot_date=date(2026, 6, 1),
            total_value_inr=1000.0,
        )

        mem = InMemoryUnitOfWork()
        with mem:
            mem.audit_ledger.record_run(a1)
            mem.portfolio_snapshots.save_portfolio_snapshot(p1)
            with pytest.raises(PersistenceValidationError):
                mem.audit_ledger.record_run(a1)
            with pytest.raises(PersistenceValidationError):
                mem.portfolio_snapshots.save_portfolio_snapshot(p1)
            mem.commit()

        with SqlAlchemyUnitOfWork(session_factory) as sql_uow:
            sql_uow.audit_ledger.record_run(a1)
            sql_uow.portfolio_snapshots.save_portfolio_snapshot(p1)
            with pytest.raises(PersistenceValidationError):
                sql_uow.audit_ledger.record_run(a1)
            with pytest.raises(PersistenceValidationError):
                sql_uow.portfolio_snapshots.save_portfolio_snapshot(p1)
            sql_uow.commit()
    finally:
        engine.dispose()


def test_interleaved_idempotency_and_churn_savepoint_recovery_on_sqlite(tmp_path: Path) -> None:
    """Simulated pre-insert race triggers real SQLite IntegrityError and proves savepoint recovery."""
    engine, session_factory = _setup_sqlite_uow_factory(tmp_path)
    try:
        # 1. Seed winner in Tx1 before Tx2 races on Idempotency-Key
        with SqlAlchemyUnitOfWork(session_factory) as uow1:
            uow1.audit_ledger.record_run(
                CalculationAuditRecord(
                    audit_id="race-winner-1",
                    tenant_id="tenant-race",
                    engine_name="risk_metrics",
                    engine_version="1.0.0",
                    config_version="v1",
                    input_digest_sha256="c" * 64,
                    as_of_date=date(2026, 6, 1),
                    status=AuditRunStatus.SUCCEEDED,
                    idempotency_key="concurrent-key-1",
                )
            )
            uow1.churn_states.save_state(
                ChurnStateSnapshot(
                    tenant_id="tenant-race",
                    entity_id="INFY",
                    engine_name="equity_scoring",
                    decision_score=0.40,
                    recommendation="HOLD",
                    evaluated_on=date(2026, 6, 1),
                )
            )
            uow1.commit()

        # Simulate Tx2's initial idempotency lookup seeing None (concurrent race before insert)
        with SqlAlchemyUnitOfWork(session_factory) as uow2:
            assert uow2._session is not None
            orig_execute = uow2._session.execute
            calls = {"n": 0}

            def _stale_first_select(stmt, *args, **kwargs):  # type: ignore[no-untyped-def]
                calls["n"] += 1
                if calls["n"] == 1:
                    return type("_Empty", (), {"scalar_one_or_none": staticmethod(lambda: None)})()
                return orig_execute(stmt, *args, **kwargs)

            uow2._session.execute = _stale_first_select  # type: ignore[method-assign]
            saved = uow2.audit_ledger.record_run(
                CalculationAuditRecord(
                    audit_id="race-loser-2",
                    tenant_id="tenant-race",
                    engine_name="risk_metrics",
                    engine_version="1.0.0",
                    config_version="v1",
                    input_digest_sha256="c" * 64,
                    as_of_date=date(2026, 6, 1),
                    status=AuditRunStatus.SUCCEEDED,
                    idempotency_key="concurrent-key-1",
                )
            )
            uow2.commit()
            assert saved.audit_id == "race-winner-1"

        # Same savepoint race with ALTERED digest must hit IntegrityError recovery -> IdempotencyConflictError
        with SqlAlchemyUnitOfWork(session_factory) as uow_conflict:
            assert uow_conflict._session is not None
            orig_execute = uow_conflict._session.execute
            calls_c = {"n": 0}

            def _stale_conflict_select(stmt, *args, **kwargs):  # type: ignore[no-untyped-def]
                calls_c["n"] += 1
                if calls_c["n"] == 1:
                    return type("_Empty", (), {"scalar_one_or_none": staticmethod(lambda: None)})()
                return orig_execute(stmt, *args, **kwargs)

            uow_conflict._session.execute = _stale_conflict_select  # type: ignore[method-assign]
            with pytest.raises(IdempotencyConflictError):
                uow_conflict.audit_ledger.record_run(
                    CalculationAuditRecord(
                        tenant_id="tenant-race",
                        engine_name="risk_metrics",
                        engine_version="1.0.0",
                        config_version="v1",
                        input_digest_sha256="d" * 64,
                        as_of_date=date(2026, 6, 1),
                        status=AuditRunStatus.SUCCEEDED,
                        idempotency_key="concurrent-key-1",
                    )
                )

        # 2. Simulate Tx2 missing initial churn SELECT -> savepoint catches IntegrityError & updates existing row
        with SqlAlchemyUnitOfWork(session_factory) as uow_churn2:
            assert uow_churn2._session is not None
            orig_execute = uow_churn2._session.execute
            calls_ch = {"n": 0}

            def _stale_churn_select(stmt, *args, **kwargs):  # type: ignore[no-untyped-def]
                calls_ch["n"] += 1
                if calls_ch["n"] == 1:
                    return type("_Empty", (), {"scalar_one_or_none": staticmethod(lambda: None)})()
                return orig_execute(stmt, *args, **kwargs)

            uow_churn2._session.execute = _stale_churn_select  # type: ignore[method-assign]
            uow_churn2.churn_states.save_state(
                ChurnStateSnapshot(
                    tenant_id="tenant-race",
                    entity_id="INFY",
                    engine_name="equity_scoring",
                    decision_score=0.92,
                    recommendation="STRONG_BUY",
                    evaluated_on=date(2026, 6, 1),
                )
            )
            uow_churn2.commit()

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            latest = uow.churn_states.get_latest_state(
                tenant_id="tenant-race", entity_id="INFY", engine_name="equity_scoring"
            )
            assert latest is not None
            assert latest.decision_score == 0.92
            assert latest.recommendation == "STRONG_BUY"
    finally:
        engine.dispose()
