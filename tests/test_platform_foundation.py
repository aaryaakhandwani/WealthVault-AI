"""Tests for provider-neutral auth boundary, audit hashing, and transactional UnitOfWork."""

from __future__ import annotations

from datetime import date

import pytest
from fastapi import Depends, Request
from fastapi.testclient import TestClient

from src.core.config import Settings
from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    ChurnStateSnapshot,
    InMemoryUnitOfWork,
    compute_canonical_payload_digest,
)
from src.core.security import (
    AuthPrincipal,
    AuthenticationRequiredError,
    get_current_principal,
    require_scopes,
)
from src.financial.schemas import FinancialAnalysisRequest, StatementPeriodMetadata
from src.financial.enums import PeriodType, StatementBasis
from src.main import create_app


class _HeaderTokenVerifier:
    """Test verifier modeling external token validation without choosing an IdP."""

    async def verify(self, request: Request) -> AuthPrincipal:
        token = request.headers.get("Authorization", "")
        if token == "Bearer valid-read":
            return AuthPrincipal(
                subject="user-123",
                auth_mechanism="test-bearer",
                scopes=frozenset({"portfolio:read"}),
                tenant_id="tenant-a",
                is_authenticated=True,
            )
        if token == "Bearer valid-admin":
            return AuthPrincipal(
                subject="admin-1",
                auth_mechanism="test-bearer",
                scopes=frozenset({"portfolio:read", "portfolio:write"}),
                tenant_id="tenant-a",
                is_authenticated=True,
            )
        raise AuthenticationRequiredError("Missing or invalid Bearer token.")


def test_required_auth_fails_closed_without_verifier() -> None:
    """AUTH_ENFORCEMENT_MODE='required' without AuthVerifier must fail closed at app startup."""
    with pytest.raises(ValueError, match="requires an explicit AuthVerifier"):
        create_app(settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"))


def test_auth_boundary_enforces_api_routes_while_keeping_probes_public() -> None:
    """When auth is enforced, /health and /ready stay public while /api/v1/* enforces verifier & scopes."""
    app = create_app(
        settings_override=Settings(AUTH_ENFORCEMENT_MODE="required"),
        auth_verifier=_HeaderTokenVerifier(),
    )

    @app.get("/api/v1/_scope_check", dependencies=[Depends(require_scopes("portfolio:write"))])
    def _write_route(principal: AuthPrincipal = Depends(get_current_principal)) -> dict[str, str | None]:
        return {"subject": principal.subject, "tenant_id": principal.tenant_id}

    with TestClient(app) as client:
        # Infra probes remain reachable for orchestrators/load balancers
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 200

        # Missing credentials rejected with 401
        assert client.get("/api/v1/health").status_code == 401

        # Valid token succeeds on standard v1 route, fails 403 on higher-privilege scope route
        ok_res = client.get(
            "/api/v1/health",
            headers={"Authorization": "Bearer valid-read"},
        )
        assert ok_res.status_code == 200

        denied = client.get(
            "/api/v1/_scope_check",
            headers={"Authorization": "Bearer valid-read"},
        )
        assert denied.status_code == 403

        allowed = client.get(
            "/api/v1/_scope_check",
            headers={"Authorization": "Bearer valid-admin"},
        )
        assert allowed.status_code == 200
        assert allowed.json() == {"subject": "admin-1", "tenant_id": "tenant-a"}


def test_canonical_payload_digest_determinism_across_dicts_and_models() -> None:
    """Identical semantic dicts/models produce identical SHA-256 input digests."""
    d1 = {"b": 2, "a": {"y": [1, 2], "x": "INR"}}
    d2 = {"a": {"x": "INR", "y": [1, 2]}, "b": 2}
    assert compute_canonical_payload_digest(d1) == compute_canonical_payload_digest(d2)
    assert len(compute_canonical_payload_digest(d1)) == 64

    req = FinancialAnalysisRequest(
        company_id="TCS",
        current_metadata=StatementPeriodMetadata(
            period_start=date(2025, 4, 1),
            period_end=date(2026, 3, 31),
            period_type=PeriodType.ANNUAL,
            statement_basis=StatementBasis.CONSOLIDATED,
            source_type="ANNUAL_REPORT",
            source_reference="AR-26",
        ),
    )
    assert compute_canonical_payload_digest(req) == compute_canonical_payload_digest(
        req.model_dump(mode="json")
    )


def test_in_memory_unit_of_work_commit_rollback_and_point_in_time_churn() -> None:
    """Verify transactional rollback, tenant isolation, and point-in-time churn lookup."""
    audit_store: list[CalculationAuditRecord] = []
    churn_store: list[ChurnStateSnapshot] = []

    # Rolled-back UoW leaves zero records
    with InMemoryUnitOfWork(audit_store, churn_store) as uow:
        uow.audit_ledger.record_run(
            CalculationAuditRecord(
                tenant_id="tenant-a",
                engine_name="equity_scoring",
                engine_version="1.0.0",
                config_version="cfg-1",
                input_digest_sha256="a" * 64,
                as_of_date=date(2026, 6, 30),
                status=AuditRunStatus.SUCCEEDED,
            )
        )
        uow.churn_states.save_state(
            ChurnStateSnapshot(
                tenant_id="tenant-a",
                entity_id="TCS",
                engine_name="equity_scoring",
                decision_score=0.82,
                recommendation="BUY",
                evaluated_on=date(2026, 6, 30),
            )
        )
        # Exit without commit() -> implicit rollback
    assert audit_store == []
    assert churn_store == []

    # Committed UoW saves states; point-in-time query blocks future leakage & cross-tenant access
    with InMemoryUnitOfWork(audit_store, churn_store) as uow:
        uow.churn_states.save_state(
            ChurnStateSnapshot(
                tenant_id="tenant-a",
                entity_id="TCS",
                engine_name="equity_scoring",
                decision_score=0.65,
                recommendation="HOLD",
                evaluated_on=date(2026, 6, 1),
            )
        )
        uow.churn_states.save_state(
            ChurnStateSnapshot(
                tenant_id="tenant-a",
                entity_id="TCS",
                engine_name="equity_scoring",
                decision_score=0.85,
                recommendation="BUY",
                evaluated_on=date(2026, 7, 15),
            )
        )
        uow.commit()

    reader_uow = InMemoryUnitOfWork(audit_store, churn_store)
    pit_june = reader_uow.churn_states.get_latest_state(
        tenant_id="tenant-a",
        entity_id="TCS",
        engine_name="equity_scoring",
        as_of_date=date(2026, 6, 30),
    )
    assert pit_june is not None
    assert pit_june.recommendation == "HOLD"
    assert pit_june.evaluated_on == date(2026, 6, 1)

    pit_aug = reader_uow.churn_states.get_latest_state(
        tenant_id="tenant-a",
        entity_id="TCS",
        engine_name="equity_scoring",
        as_of_date=date(2026, 8, 1),
    )
    assert pit_aug is not None
    assert pit_aug.recommendation == "BUY"

    # Cross-tenant read must return None
    assert (
        reader_uow.churn_states.get_latest_state(
            tenant_id="tenant-b",
            entity_id="TCS",
            engine_name="equity_scoring",
            as_of_date=date(2026, 8, 1),
        )
        is None
    )
