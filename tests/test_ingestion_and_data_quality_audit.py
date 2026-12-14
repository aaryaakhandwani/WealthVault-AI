"""Adversarial data-quality, normalization, replay, rollback & observability ingestion tests."""

from __future__ import annotations

import io
import json
import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from src.core.config import Settings
from src.core.csv_ingestion import (
    CsvFundamentalFilingProvider,
    CsvMarketDataProvider,
    _DEFAULT_MAX_CSV_COLUMNS,
    parse_corporate_actions_csv,
    parse_market_prices_csv,
    parse_point_in_time_filings_csv,
    persist_filing_batch,
)
from src.core.ingestion_contracts import (
    CorporateActionEvent,
    IngestionValidationError,
    PointInTimeFilingRecord,
    RawMarketObservation,
    adjust_series_for_corporate_actions,
    resolve_point_in_time_records,
)
from src.core.logging_config import JsonLogFormatter, configure_logging
from src.core.persistence import (
    IdempotencyConflictError,
    InMemoryUnitOfWork,
    InputSnapshotRecord,
    PersistenceValidationError,
    compute_canonical_payload_digest,
)
from src.core.security import AuthPrincipal
from src.db import SqlAlchemyUnitOfWork, create_db_engine, create_session_factory
from src.main import create_app


def test_truncated_rows_syntax_errors_unicode_digits_and_oversize_inputs_rejected() -> None:
    """Reject truncated rows, unclosed quotes, Unicode digits, header bombs, and oversize payloads."""
    # Short/truncated CSV row must NOT silently backfill optional fields with None/""
    with pytest.raises(IngestionValidationError, match="missing expected columns"):
        parse_market_prices_csv(
            "symbol,trade_date,raw_close,raw_shares_outstanding\n"
            "TCS,2026-03-01,100.0\n"
        )
    with pytest.raises(IngestionValidationError, match="missing expected columns"):
        parse_corporate_actions_csv(
            "symbol,ex_date,ratio_new_per_old,action_type,source_reference\n"
            "TCS,2026-03-01,2.0,SPLIT\n"
        )
    with pytest.raises(IngestionValidationError, match="missing expected columns"):
        parse_point_in_time_filings_csv(
            "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue,inventory\n"
            "TCS,2026-03-31,CONSOLIDATED,2026-04-20,0,250000\n"
        )

    # Malformed CSV syntax (e.g., field size / EOF inside NUL or malformed csv.Error) mapped cleanly
    with pytest.raises(IngestionValidationError):
        parse_market_prices_csv("symbol,trade_date,raw_close\n\"TCS,2026-03-01,100.0")

    # Unicode superscript digit "²" passes str.isdigit() in Python but must raise IngestionValidationError
    with pytest.raises(IngestionValidationError, match="invalid restatement_sequence"):
        parse_point_in_time_filings_csv(
            "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue\n"
            "TCS,2026-03-31,CONSOLIDATED,2026-04-20,\u00b2,250000\n"
        )

    # Oversize character count fast-rejected without allocating large UTF-8 buffer
    with pytest.raises(IngestionValidationError, match="max_bytes"):
        parse_market_prices_csv("a" * 200, max_bytes=100)

    # Header-column bomb rejected before processing rows
    many_cols = ",".join(f"c{i}" for i in range(_DEFAULT_MAX_CSV_COLUMNS + 1))
    with pytest.raises(IngestionValidationError, match="maximum allowed columns"):
        parse_market_prices_csv(f"symbol,trade_date,raw_close,{many_cols}\n")

    # DB column length caps enforced on metadata at parse time
    long_sym = "S" * 65
    with pytest.raises(IngestionValidationError, match="maximum length of 64"):
        parse_market_prices_csv(f"symbol,trade_date,raw_close\n{long_sym},2026-03-01,100.0\n")

    # batch.source_reference returns trimmed string
    batch = parse_market_prices_csv(
        "symbol,trade_date,raw_close\nTCS,2026-03-01,100.0\n",
        default_source_reference="  NSE_BHAV  ",
    )
    assert batch.source_reference == "NSE_BHAV"


def test_csv_providers_and_contracts_enforce_runtime_date_type_finite_and_determinism() -> None:
    """Reject inverted date ranges even with as_of_date, blank lookups, bad action types, and NaN payloads."""
    mkt = CsvMarketDataProvider.from_csv_texts(
        "symbol,trade_date,raw_close\nTCS,2026-03-01,100.0\n"
    )
    with pytest.raises(IngestionValidationError, match="start_date cannot exceed end_date"):
        mkt.fetch_adjusted_price_history(
            "TCS",
            start_date=date(2026, 3, 10),
            end_date=date(2026, 3, 1),
            as_of_date=date(2026, 2, 15),
        )
    with pytest.raises(IngestionValidationError, match="blank 'symbol'"):
        mkt.fetch_price_history("   ", start_date=date(2026, 3, 1), end_date=date(2026, 3, 2))

    filings_provider = CsvFundamentalFilingProvider.from_csv_text(
        "entity_id,period_end,statement_basis,available_as_of,revenue\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-04-20,250000\n"
    )
    assert len(filings_provider.fetch_filings("  TCS  ", as_of_date=date(2026, 4, 30))) == 1
    with pytest.raises(IngestionValidationError, match="blank 'entity_id'"):
        filings_provider.fetch_filings("  ", as_of_date=date(2026, 4, 30))

    # Runtime dataclass invariants
    with pytest.raises(IngestionValidationError, match="action_type"):
        CorporateActionEvent(
            ex_date=date(2026, 3, 1),
            ratio_new_per_old=2.0,
            action_type="CASH_DIVIDEND",  # type: ignore[arg-type]
            source_reference="NSE",
        )
    with pytest.raises(IngestionValidationError, match="datetime.date"):
        RawMarketObservation(
            trade_date=datetime(2026, 3, 1, 9, 15),
            raw_close=100.0,
            source_reference="NSE",
        )
    with pytest.raises(IngestionValidationError, match="source_reference"):
        RawMarketObservation(trade_date=date(2026, 3, 1), raw_close=100.0, source_reference="  ")
    with pytest.raises(IngestionValidationError, match="non-finite"):
        PointInTimeFilingRecord(
            entity_id="TCS",
            period_end=date(2026, 3, 31),
            statement_basis="CONSOLIDATED",
            available_as_of=date(2026, 4, 20),
            payload={"rev": float("nan")},
        )

    # Duplicate trade_date rejected in corporate-action adjustment
    with pytest.raises(IngestionValidationError, match="Duplicate trade_date"):
        adjust_series_for_corporate_actions(
            [
                RawMarketObservation(trade_date=date(2026, 3, 1), raw_close=100.0),
                RawMarketObservation(trade_date=date(2026, 3, 1), raw_close=102.0),
            ],
            [],
        )

    # Duplicate version key rejected and excluded_future_records sorted deterministically
    r_fut_b = PointInTimeFilingRecord(
        entity_id="ZETA",
        period_end=date(2026, 3, 31),
        statement_basis="CONSOLIDATED",
        available_as_of=date(2026, 9, 1),
        restatement_sequence=0,
    )
    r_fut_a = PointInTimeFilingRecord(
        entity_id="ALPHA",
        period_end=date(2026, 3, 31),
        statement_basis="CONSOLIDATED",
        available_as_of=date(2026, 9, 1),
        restatement_sequence=0,
    )
    resolved_order_1 = resolve_point_in_time_records([r_fut_b, r_fut_a], as_of_date=date(2026, 5, 1))
    resolved_order_2 = resolve_point_in_time_records([r_fut_a, r_fut_b], as_of_date=date(2026, 5, 1))
    assert [r.entity_id for r in resolved_order_1.excluded_future_records] == ["ALPHA", "ZETA"]
    assert resolved_order_1.excluded_future_records == resolved_order_2.excluded_future_records

    with pytest.raises(IngestionValidationError, match="Duplicate filing version key"):
        resolve_point_in_time_records([r_fut_a, r_fut_a], as_of_date=date(2026, 10, 1))


def test_persistence_digest_nan_rejection_and_api_whitespace_query_422(tmp_path: Path) -> None:
    """Reject NaN in canonical digesting/snapshots and return 422 on whitespace query filters."""
    with pytest.raises(PersistenceValidationError, match="non-finite"):
        compute_canonical_payload_digest({"metric": float("nan")})

    with pytest.raises(PersistenceValidationError, match="64-character hexadecimal"):
        InputSnapshotRecord(
            tenant_id="t1",
            entity_id="TCS",
            source_domain="FILING",
            period_end=date(2026, 3, 31),
            available_as_of=date(2026, 4, 20),
            statement_basis="CONSOLIDATED",
            restatement_sequence=0,
            payload_digest_sha256="short",
        )

    db_file = tmp_path / "audit_ws.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    class _TenantVerifier:
        async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
            return AuthPrincipal(
                subject="user-1",
                auth_mechanism="oidc_jwt",
                scopes=frozenset(),
                tenant_id="tenant-a",
                is_authenticated=True,
            )

    app: FastAPI = create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            AUTH_ENFORCEMENT_MODE="required",
            DATABASE_URL=db_url,
        ),
        auth_verifier=_TenantVerifier(),
    )
    with TestClient(app) as client:
        r_snap = client.get(
            "/api/v1/audit/input-snapshots/resolve",
            params={
                "entity_id": "   ",
                "source_domain": "FILING",
                "period_end": "2026-03-31",
                "statement_basis": "CONSOLIDATED",
                "as_of_date": "2026-05-01",
            },
        )
        assert r_snap.status_code == 422
        r_churn = client.get(
            "/api/v1/audit/churn-states/latest",
            params={"entity_id": "   ", "engine_name": "equity_scoring"},
        )
        assert r_churn.status_code == 422


def test_persist_filing_batch_replay_rollback_tenant_isolation_and_safe_logging(
    tmp_path: Path,
) -> None:
    """Verify atomic rollback, idempotent replay, tenant isolation, and leak-free JSON logs."""
    log_buf = io.StringIO()
    ingest_logger = logging.getLogger("wealthvault.ingestion")
    mem_handler = logging.StreamHandler(log_buf)
    mem_handler.setFormatter(JsonLogFormatter())

    csv_batch_1 = (
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue_secret_marker\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-04-20,0,9876543.21\n"
        "INFY,2026-03-31,CONSOLIDATED,2026-04-22,0,1234567.89\n"
    )
    csv_batch_conflict = (
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue_secret_marker\n"
        "TCS,2026-03-31,CONSOLIDATED,2026-04-20,0,7777777.0\n"
    )
    csv_batch_partial_dup = (
        "entity_id,period_end,statement_basis,available_as_of,restatement_sequence,revenue_secret_marker\n"
        "WIPRO,2026-03-31,CONSOLIDATED,2026-04-25,0,444444.0\n"
        "INFY,2026-03-31,CONSOLIDATED,2026-04-22,0,1234567.89\n"
    )

    # Migrate SQLite DB before attaching handler so Alembic fileConfig does not alter test logger setup
    db_file = tmp_path / "batch_ingest.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    configure_logging(log_format="text", log_level="INFO")
    ingest_logger.addHandler(mem_handler)

    batch_1 = parse_point_in_time_filings_csv(csv_batch_1)
    batch_conflict = parse_point_in_time_filings_csv(csv_batch_conflict)
    batch_partial = parse_point_in_time_filings_csv(csv_batch_partial_dup)

    engine = create_db_engine(db_url)
    sf = create_session_factory(engine)

    mem_stores: tuple[list[Any], list[Any], list[Any], list[Any]] = ([], [], [], [])

    def _new_uow(backend: str):  # type: ignore[no-untyped-def]
        if backend == "memory":
            return InMemoryUnitOfWork(*mem_stores)
        return SqlAlchemyUnitOfWork(sf)

    try:
        for backend in ("memory", "sqlite"):
            # 1. Initial tenant-scoped persist
            with _new_uow(backend) as uow:
                res1 = persist_filing_batch(
                    uow,
                    tenant_id="tenant-alpha",
                    batch=batch_1,
                    idempotency_key="batch-key-1",
                )
                uow.commit()
            assert res1.replayed is False
            assert res1.snapshots_persisted == 2

            # 2. Exact idempotent replay returns original audit_id without duplicating snapshots
            with _new_uow(backend) as uow:
                replay = persist_filing_batch(
                    uow,
                    tenant_id="tenant-alpha",
                    batch=batch_1,
                    idempotency_key="batch-key-1",
                )
                uow.commit()
            assert replay.replayed is True
            assert replay.snapshots_persisted == 0
            assert replay.audit_record.audit_id == res1.audit_record.audit_id

            # 3. Reusing idempotency_key with changed CSV digest fails with IdempotencyConflictError
            with pytest.raises(IdempotencyConflictError):
                with _new_uow(backend) as uow:
                    persist_filing_batch(
                        uow,
                        tenant_id="tenant-alpha",
                        batch=batch_conflict,
                        idempotency_key="batch-key-1",
                    )

            # 4. Partial batch collision on row 2 (INFY) MUST roll back row 1 (WIPRO) & audit run
            with pytest.raises(PersistenceValidationError):
                with _new_uow(backend) as uow:
                    persist_filing_batch(
                        uow,
                        tenant_id="tenant-alpha",
                        batch=batch_partial,
                        idempotency_key="batch-key-partial",
                    )
                    uow.commit()

            with _new_uow(backend) as uow:
                assert (
                    uow.input_snapshots.resolve_point_in_time(
                        tenant_id="tenant-alpha",
                        entity_id="WIPRO",
                        source_domain="fundamental_filing",
                        period_end=date(2026, 3, 31),
                        statement_basis="CONSOLIDATED",
                        as_of_date=date(2026, 5, 1),
                    )
                    is None
                )
                # Candidate audit record for failed batch was also rolled back
                assert (
                    uow.audit_ledger.list_runs_by_input_digest(
                        tenant_id="tenant-alpha",
                        digest=batch_partial.content_digest_sha256,
                    )
                    == []
                )
                # Tenant-B cannot read tenant-alpha snapshots
                assert (
                    uow.input_snapshots.resolve_point_in_time(
                        tenant_id="tenant-beta",
                        entity_id="TCS",
                        source_domain="fundamental_filing",
                        period_end=date(2026, 3, 31),
                        statement_basis="CONSOLIDATED",
                        as_of_date=date(2026, 5, 1),
                    )
                    is None
                )

            # Same CSV imported by tenant-beta works cleanly under its own tenant scope
            with _new_uow(backend) as uow:
                res_beta = persist_filing_batch(
                    uow,
                    tenant_id="tenant-beta",
                    batch=batch_1,
                    idempotency_key="batch-key-1",
                )
                uow.commit()
            assert res_beta.replayed is False
            assert res_beta.snapshots_persisted == 2
            assert res_beta.audit_record.audit_id != res1.audit_record.audit_id
    finally:
        engine.dispose()
        ingest_logger.removeHandler(mem_handler)
        mem_handler.close()

    # 5. Structured logging contains safe metadata and ZERO raw financial figures
    rendered_logs = [line for line in log_buf.getvalue().splitlines() if line.strip()]
    assert any('"operation":"persist_filing_batch"' in line for line in rendered_logs)
    assert any('"audit_id":' in line for line in rendered_logs)
    joined_logs = "\n".join(rendered_logs)
    for sensitive in ("9876543.21", "1234567.89", "444444", "revenue_secret_marker"):
        assert sensitive not in joined_logs
    for line in rendered_logs:
        parsed = json.loads(line)
        assert parsed["logger"] == "wealthvault.ingestion"
