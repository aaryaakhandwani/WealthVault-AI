"""Live PostgreSQL 16 migration, CHECK constraint, JSONB savepoint, and API persistence tests.

Executed automatically in GitHub Actions `postgres-integration` against `postgres:16-alpine`,
and locally whenever `WEALTHVAULT_TEST_POSTGRES_URL` is exported.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from src.core.config import Settings
from src.core.csv_ingestion import (
    parse_point_in_time_filings_csv,
    persist_filing_batch,
)
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    ChurnStateSnapshot,
    IdempotencyConflictError,
    InputSnapshotRecord,
    PersistenceValidationError,
    PortfolioSnapshotRecord,
)
from src.core.security import AuthPrincipal
from src.db import SqlAlchemyUnitOfWork, create_db_engine, create_session_factory
from src.db.models import Base
from src.liquidation.enums import AssetClass, AssetType
from src.main import create_app
from src.portfolio import HoldingPositionInput, PortfolioValuationRequest, RebalanceProposalRequest

_PG_URL = os.environ.get("WEALTHVAULT_TEST_POSTGRES_URL", "").strip()
pytestmark = pytest.mark.skipif(
    not _PG_URL,
    reason="WEALTHVAULT_TEST_POSTGRES_URL is not set; skipping live PostgreSQL 16 suite.",
)


def _alembic_cfg(db_url: str) -> Config:
    repo_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def test_postgres16_migrations_constraints_savepoints_and_api_audit() -> None:
    """Verify full Alembic upgrade/downgrade, Postgres CHECK constraints, JSONB, and API audit flows."""
    cfg = _alembic_cfg(_PG_URL)

    # Clean baseline -> upgrade head (0002) -> downgrade 0001 -> downgrade base -> upgrade head
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")

    engine = create_db_engine(_PG_URL)
    inspector = inspect(engine)
    assert set(Base.metadata.tables.keys()).issubset(set(inspector.get_table_names()))
    for table_name, table in Base.metadata.tables.items():
        pg_cols = {c["name"]: c for c in inspector.get_columns(table_name)}
        orm_cols = {c.name: c for c in table.columns}
        assert set(pg_cols.keys()) == set(orm_cols.keys())
        for col_name, orm_col in orm_cols.items():
            assert bool(pg_cols[col_name]["nullable"]) == bool(orm_col.nullable)
        pg_uqs = {
            uq["name"]: tuple(uq["column_names"])
            for uq in inspector.get_unique_constraints(table_name)
        }
        orm_uqs = {
            c.name: tuple(col.name for col in c.columns)
            for c in table.constraints
            if c.__class__.__name__ == "UniqueConstraint"
        }
        assert pg_uqs == orm_uqs
        pg_cks = {ck["name"] for ck in inspector.get_check_constraints(table_name)}
        orm_cks = {c.name for c in table.constraints if c.__class__.__name__ == "CheckConstraint"}
        assert orm_cks <= pg_cks

    # Verify PostgreSQL 16 enforces 0002 CHECK constraints natively
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO input_snapshots "
                    "(snapshot_id, tenant_id, entity_id, source_domain, period_end, available_as_of, "
                    "statement_basis, restatement_sequence, payload_digest_sha256, normalized_payload_json, created_at_utc) "
                    "VALUES ('pg-bad-1', 't1', 'E1', 'financial', '2026-06-30', '2026-05-01', 'CONSOLIDATED', 0, 'x', '{}'::jsonb, NOW())"
                )
            )
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO portfolio_snapshots "
                    "(portfolio_snapshot_id, tenant_id, portfolio_id, snapshot_date, total_value_inr, target_weights_json) "
                    "VALUES ('pg-bad-p1', 't1', 'P1', '2026-06-30', -1.0, '{}'::jsonb)"
                )
            )

    command.downgrade(cfg, "0001_initial_tenant_persistence")
    command.downgrade(cfg, "base")
    assert inspect(engine).get_table_names() == ["alembic_version"]
    command.upgrade(cfg, "head")

    session_factory = create_session_factory(engine)
    # Savepoint duplicate snapshot recovery in real PostgreSQL
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        snap = InputSnapshotRecord(
            tenant_id="pg-tenant-a",
            entity_id="TCS",
            source_domain="financial_statement",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 5, 1),
            statement_basis="CONSOLIDATED",
            restatement_sequence=0,
            payload_digest_sha256="a" * 64,
            normalized_payload_json={"revenue": 1000.0},
        )
        uow.input_snapshots.save_snapshot(snap)
        with pytest.raises(PersistenceValidationError):
            uow.input_snapshots.save_snapshot(snap)

        uow.portfolio_snapshots.save_portfolio_snapshot(
            PortfolioSnapshotRecord(
                tenant_id="pg-tenant-a",
                portfolio_id="PG_PORT",
                snapshot_date=date(2026, 5, 1),
                total_value_inr=100_000.0,
                target_weights_json={"EQ": 1.0},
            )
        )
        uow.commit()

    engine.dispose()

    # Boot FastAPI in strict production config against PostgreSQL 16 + HTTPS JWKS URL
    class _PgVerifier:
        async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
            t = request.headers.get("X-Test-Tenant", "pg-tenant-a")
            return AuthPrincipal(
                subject="pg-user",
                auth_mechanism="oidc_jwt",
                scopes=frozenset({"portfolio:write", "audit:read"}),
                tenant_id=t,
                is_authenticated=True,
            )

    prod_app = create_app(
        settings_override=Settings(
            ENVIRONMENT="production",
            DEBUG=False,
            AUTH_ENFORCEMENT_MODE="required",
            OIDC_JWKS_URL="https://idp.example.com/.well-known/jwks.json",
            TRUSTED_HOSTS=["testserver", "127.0.0.1"],
            ALLOWED_ORIGINS=["https://app.wealthvault.example"],
            DATABASE_URL=_PG_URL,
        ),
        auth_verifier=_PgVerifier(),
    )

    req_payload = RebalanceProposalRequest(
        portfolio=PortfolioValuationRequest(
            portfolio_id="PG_PORT",
            valuation_date=date(2026, 5, 1),
            holdings=[
                HoldingPositionInput(
                    holding_id="EQ",
                    asset_type=AssetType.STOCK,
                    asset_class=AssetClass.EQUITY,
                    market_value=100_000.0,
                )
            ],
        ),
        target_weights={"EQ": 0.75, "CASH": 0.25},
    ).model_dump(mode="json")

    with TestClient(prod_app) as client:
        ready = client.get("/ready")
        assert ready.status_code == 200
        assert ready.json()["database"] == "ok"

        res = client.post(
            "/api/v1/portfolio/rebalance-proposal",
            headers={"X-Test-Tenant": "pg-tenant-a", "Idempotency-Key": "pg-k1"},
            json=req_payload,
        )
        assert res.status_code == 200
        audit_id = res.headers["X-Audit-ID"]

        # Same Idempotency-Key with altered weights returns 409 Conflict in PostgreSQL
        conflict_payload = {
            **req_payload,
            "target_weights": {"EQ": 0.50, "CASH": 0.50},
        }
        assert (
            client.post(
                "/api/v1/portfolio/rebalance-proposal",
                headers={"X-Test-Tenant": "pg-tenant-a", "Idempotency-Key": "pg-k1"},
                json=conflict_payload,
            ).status_code
            == 409
        )

        # Same tenant retrieves persisted audit run; different tenant gets 404
        assert (
            client.get(
                f"/api/v1/audit/runs/{audit_id}",
                headers={"X-Test-Tenant": "pg-tenant-a"},
            ).status_code
            == 200
        )
        assert (
            client.get(
                f"/api/v1/audit/runs/{audit_id}",
                headers={"X-Test-Tenant": "pg-tenant-b"},
            ).status_code
            == 404
        )

        # Verify /portfolio/snapshots, /audit/input-snapshots, and /audit/churn-states against live Postgres 16
        ps = client.post(
            "/api/v1/portfolio/snapshots",
            headers={"X-Test-Tenant": "pg-tenant-a"},
            json={
                "portfolio_id": "PG_PORT",
                "snapshot_date": "2026-05-02",
                "total_value_inr": 102_500.0,
                "target_weights_json": {"EQ": 0.75, "CASH": 0.25},
                "audit_id": audit_id,
            },
        )
        assert ps.status_code == 201
        assert (
            len(
                client.get(
                    "/api/v1/portfolio/PG_PORT/snapshots",
                    headers={"X-Test-Tenant": "pg-tenant-a"},
                ).json()
            )
            == 2
        )
        assert (
            client.get(
                "/api/v1/portfolio/PG_PORT/snapshots",
                headers={"X-Test-Tenant": "pg-tenant-b"},
            ).json()
            == []
        )

        cs = client.post(
            "/api/v1/audit/churn-states",
            headers={"X-Test-Tenant": "pg-tenant-a"},
            json={
                "entity_id": "TCS",
                "engine_name": "equity_scoring",
                "decision_score": 0.88,
                "recommendation": "BUY",
                "evaluated_on": "2026-05-02",
                "audit_id": audit_id,
            },
        )
        assert cs.status_code == 201
        assert (
            client.get(
                "/api/v1/audit/churn-states/latest",
                headers={"X-Test-Tenant": "pg-tenant-a"},
                params={"entity_id": "TCS", "engine_name": "equity_scoring"},
            ).json()["decision_score"]
            == 0.88
        )
        # NUL bytes in JSONB payload must return 422 cleanly (never Postgres 503 DataError)
        assert (
            client.post(
                "/api/v1/audit/input-snapshots",
                headers={"X-Test-Tenant": "pg-tenant-a"},
                json={
                    "entity_id": "TCS",
                    "source_domain": "FILING",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-04-20",
                    "statement_basis": "CONSOLIDATED",
                    "normalized_payload_json": {"note": "nul\x00byte"},
                },
            ).status_code
            == 422
        )

    # Concurrent Postgres 16 savepoint recovery for idempotency & churn upsert
    race_engine = create_db_engine(_PG_URL, pool_size=6, max_overflow=4)
    pg_sf = create_session_factory(race_engine)

    def _pg_race_idemp(idx: int) -> str:
        with SqlAlchemyUnitOfWork(pg_sf) as uow:
            saved = uow.audit_ledger.record_run(
                CalculationAuditRecord(
                    audit_id=f"pg-race-{idx}",
                    tenant_id="pg-race-tenant",
                    engine_name="risk_metrics",
                    engine_version="1.0.0",
                    config_version="v1",
                    input_digest_sha256="e" * 64,
                    as_of_date=date(2026, 6, 1),
                    status=AuditRunStatus.SUCCEEDED,
                    idempotency_key="pg-concurrent-key",
                )
            )
            uow.commit()
            return saved.audit_id

    def _pg_race_churn(idx: int) -> None:
        with SqlAlchemyUnitOfWork(pg_sf) as uow:
            uow.churn_states.save_state(
                ChurnStateSnapshot(
                    tenant_id="pg-race-tenant",
                    entity_id="TCS",
                    engine_name="equity_scoring",
                    decision_score=0.5 + (idx * 0.01),
                    recommendation="BUY",
                    evaluated_on=date(2026, 6, 1),
                )
            )
            uow.commit()

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            raced_ids = list(pool.map(_pg_race_idemp, range(8)))
            list(pool.map(_pg_race_churn, range(8)))
        assert len(set(raced_ids)) == 1
        with pg_sf() as s:
            row_count = s.execute(
                text("SELECT COUNT(*) FROM churn_state_history WHERE tenant_id = 'pg-race-tenant'")
            ).scalar_one()
            assert row_count == 1
    finally:
        race_engine.dispose()

    # Verify live Postgres 16 transactional filing-batch persistence, replay, and atomic rollback
    batch_ok = parse_point_in_time_filings_csv(
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue\n"
        "PG_ENT1,2026-03-31,CONSOLIDATED,2026-04-20,0,5000.0\n"
        "PG_ENT2,2026-03-31,CONSOLIDATED,2026-04-21,0,6000.0\n"
    )
    batch_partial_dup = parse_point_in_time_filings_csv(
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue\n"
        "PG_ENT_ROLLBACK,2026-03-31,CONSOLIDATED,2026-04-25,0,7000.0\n"
        "PG_ENT2,2026-03-31,CONSOLIDATED,2026-04-21,0,6000.0\n"
    )
    batch_engine = create_db_engine(_PG_URL, pool_size=6, max_overflow=4)
    batch_sf = create_session_factory(batch_engine)
    try:
        def _pg_batch_worker(_idx: int) -> tuple[str, bool, int]:
            with SqlAlchemyUnitOfWork(batch_sf) as uow:
                res = persist_filing_batch(
                    uow,
                    tenant_id="pg-ingest-tenant",
                    batch=batch_ok,
                    idempotency_key="pg-batch-key-1",
                )
                uow.commit()
                return (res.audit_record.audit_id, res.replayed, res.snapshots_persisted)

        with ThreadPoolExecutor(max_workers=4) as pool:
            batch_results = list(pool.map(_pg_batch_worker, range(4)))
        assert len({r[0] for r in batch_results}) == 1
        assert sum(1 for r in batch_results if not r[1] and r[2] == 2) == 1
        assert sum(1 for r in batch_results if r[1] and r[2] == 0) == 3

        with pytest.raises(IdempotencyConflictError):
            with SqlAlchemyUnitOfWork(batch_sf) as uow:
                persist_filing_batch(
                    uow,
                    tenant_id="pg-ingest-tenant",
                    batch=batch_partial_dup,
                    idempotency_key="pg-batch-key-1",
                )

        with pytest.raises(PersistenceValidationError):
            with SqlAlchemyUnitOfWork(batch_sf) as uow:
                persist_filing_batch(
                    uow,
                    tenant_id="pg-ingest-tenant",
                    batch=batch_partial_dup,
                    idempotency_key="pg-batch-key-partial-dup",
                )
                uow.commit()

        with SqlAlchemyUnitOfWork(batch_sf) as uow:
            assert (
                uow.input_snapshots.resolve_point_in_time(
                    tenant_id="pg-ingest-tenant",
                    entity_id="PG_ENT_ROLLBACK",
                    source_domain="fundamental_filing",
                    period_end=date(2026, 3, 31),
                    statement_basis="CONSOLIDATED",
                    as_of_date=date(2026, 5, 1),
                )
                is None
            )
    finally:
        batch_engine.dispose()

    # Verify PostgreSQL statement_timeout option actually aborts long-running queries cleanly
    timeout_engine = create_db_engine(_PG_URL, statement_timeout_ms=150)
    try:
        with timeout_engine.connect() as conn:
            assert conn.execute(text("SHOW statement_timeout")).scalar() == "150ms"
            with pytest.raises(SQLAlchemyError):
                conn.execute(text("SELECT pg_sleep(1)"))
    finally:
        timeout_engine.dispose()
