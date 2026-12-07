"""Tests for persistence error resilience, bounded pagination, and OpenTelemetry tracing."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from src.core import audit_runtime
from src.core.config import Settings
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    InMemoryUnitOfWork,
    PortfolioSnapshotRecord,
)
from src.core.security import AuthPrincipal
from src.db import SqlAlchemyUnitOfWork, create_db_engine, create_session_factory
from src.main import create_app


class _TenantAuthVerifier:
    async def verify(self, request) -> AuthPrincipal:  # type: ignore[no-untyped-def]
        return AuthPrincipal(
            subject="ops-user",
            auth_mechanism="oidc_jwt",
            scopes=frozenset({"audit:read", "api:write"}),
            tenant_id=request.headers.get("X-Test-Tenant", "tenant-ops"),
            is_authenticated=True,
        )


def _migrated_sqlite_app(tmp_path: Path):  # type: ignore[no-untyped-def]
    db_file = tmp_path / "resilience.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    repo_root = Path(__file__).resolve().parents[1]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    engine = create_db_engine(db_url)
    session_factory = create_session_factory(engine)
    app = create_app(
        settings_override=Settings(
            ENVIRONMENT="staging",
            AUTH_ENFORCEMENT_MODE="required",
            DATABASE_URL=db_url,
        ),
        auth_verifier=_TenantAuthVerifier(),
        db_engine=engine,
    )
    return app, session_factory


def test_transient_sqlalchemy_error_maps_to_503_across_audit_and_snapshot_routes(
    tmp_path: Path,
) -> None:
    """SQLAlchemy operational failures on GET/POST DB routes must return 503, never 500."""
    app, _ = _migrated_sqlite_app(tmp_path)

    def _broken_session_factory():  # type: ignore[no-untyped-def]
        raise OperationalError("SELECT 1", {}, Exception("connection reset"))

    app.state.db_session_factory = _broken_session_factory

    with TestClient(app, raise_server_exceptions=False) as client:
        for method, path, payload in [
            ("GET", "/api/v1/audit/runs/run-1", None),
            ("GET", f"/api/v1/audit/runs?input_digest_sha256={'a' * 64}", None),
            (
                "POST",
                "/api/v1/audit/input-snapshots",
                {
                    "entity_id": "TCS",
                    "source_domain": "FILING",
                    "period_end": "2026-03-31",
                    "available_as_of": "2026-04-15",
                    "statement_basis": "CONSOLIDATED",
                    "normalized_payload_json": {"rev": 100.0},
                },
            ),
            (
                "POST",
                "/api/v1/portfolio/snapshots",
                {
                    "portfolio_id": "P1",
                    "snapshot_date": "2026-05-01",
                    "total_value_inr": 1000.0,
                },
            ),
            ("GET", "/api/v1/portfolio/P1/snapshots", None),
        ]:
            resp = client.request(method, path, json=payload)
            assert resp.status_code == 503, f"Expected 503 on {method} {path}, got {resp.status_code}"
            assert "connection reset" not in resp.text


def test_bounded_pagination_and_digest_normalization_in_sqlite_and_in_memory(
    tmp_path: Path,
) -> None:
    """Verify limit/offset determinism on /audit/runs and /portfolio/{id}/snapshots + InMemory UoW."""
    app, session_factory = _migrated_sqlite_app(tmp_path)
    digest = "ab" * 32

    # Seed 5 audit runs and 5 portfolio snapshots directly via SqlAlchemyUnitOfWork
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        for i in range(5):
            uow.audit_ledger.record_run(
                CalculationAuditRecord(
                    audit_id=f"audit-00{i}",
                    tenant_id="tenant-ops",
                    engine_name="risk_metrics",
                    engine_version="1.0.0",
                    config_version="v1",
                    input_digest_sha256=digest,
                    as_of_date=date(2026, 5, i + 1),
                    status=AuditRunStatus.SUCCEEDED,
                    outputs_json={"idx": i},
                    recorded_at_utc=datetime(2026, 5, 1, 10, i, 0, tzinfo=timezone.utc),
                )
            )
            uow.portfolio_snapshots.save_portfolio_snapshot(
                PortfolioSnapshotRecord(
                    portfolio_snapshot_id=f"snap-00{i}",
                    tenant_id="tenant-ops",
                    portfolio_id="PORT_PAG",
                    snapshot_date=date(2026, 5, i + 1),
                    total_value_inr=100_000.0 + i,
                )
            )
        uow.commit()

    # InMemory pagination behaves identically
    in_mem = InMemoryUnitOfWork()
    with in_mem:
        for i in range(4):
            in_mem.portfolio_snapshots.save_portfolio_snapshot(
                PortfolioSnapshotRecord(
                    portfolio_snapshot_id=f"m-{i}",
                    tenant_id="t1",
                    portfolio_id="P",
                    snapshot_date=date(2026, 5, i + 1),
                    total_value_inr=50.0 + i,
                )
            )
        in_mem.commit()
    with in_mem:
        assert [s.portfolio_snapshot_id for s in in_mem.portfolio_snapshots.list_portfolio_snapshots(tenant_id="t1", portfolio_id="P", limit=2, offset=1)] == ["m-1", "m-2"]

    with TestClient(app) as client:
        # Case-insensitive uppercase hex query normalizes to lowercase and honors limit/offset
        page = client.get(
            f"/api/v1/audit/runs?input_digest_sha256={digest.upper()}&limit=2&offset=2"
        )
        assert page.status_code == 200
        assert [row["audit_id"] for row in page.json()] == ["audit-002", "audit-003"]

        # Reject invalid non-hex digest and out-of-bounds pagination
        assert client.get(f"/api/v1/audit/runs?input_digest_sha256={'z' * 64}").status_code == 422
        assert client.get(f"/api/v1/audit/runs?input_digest_sha256={digest}&limit=501").status_code == 422

        snap_page = client.get("/api/v1/portfolio/PORT_PAG/snapshots?limit=2&offset=1")
        assert snap_page.status_code == 200
        assert [row["portfolio_snapshot_id"] for row in snap_page.json()] == ["snap-001", "snap-002"]


def test_opentelemetry_spans_recorded_without_leaking_financial_payloads(
    monkeypatch,
) -> None:
    """Verify HTTP and engine OTel spans emit safe correlation metadata only."""
    recorded_spans: list[dict[str, Any]] = []

    class _FakeSpan:
        def __init__(self, name: str) -> None:
            self.data: dict[str, Any] = {"name": name, "attributes": {}}

        def set_attribute(self, key: str, value: Any) -> None:
            self.data["attributes"][key] = value

    class _FakeTracer:
        @contextmanager
        def start_as_current_span(self, name: str) -> Iterator[_FakeSpan]:
            span = _FakeSpan(name)
            recorded_spans.append(span.data)
            yield span

    fake_tracer = _FakeTracer()
    monkeypatch.setattr("src.main.trace.get_tracer", lambda _name: fake_tracer)
    monkeypatch.setattr(audit_runtime.trace, "get_tracer", lambda _name: fake_tracer)

    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/v1/risk/metrics",
            headers={"X-Request-ID": "req-otel-01"},
            json={"subject_id": "SENSITIVE_SUBJECT_ID", "returns": [0.01, -0.02, 0.015, 0.005]},
        )
        assert resp.status_code == 200

    span_names = [s["name"] for s in recorded_spans]
    assert "HTTP POST" in span_names
    assert "wealthvault.engine.risk_metrics" in span_names

    http_span = next(s for s in recorded_spans if s["name"] == "HTTP POST")
    assert http_span["attributes"]["http.method"] == "POST"
    assert http_span["attributes"]["http.target"] == "/api/v1/risk/metrics"
    assert http_span["attributes"]["http.status_code"] == 200
    assert http_span["attributes"]["wealthvault.request_id"] == "req-otel-01"
    # Ensure financial/input payloads are never attached to span attributes
    assert "SENSITIVE_SUBJECT_ID" not in repr(recorded_spans)
