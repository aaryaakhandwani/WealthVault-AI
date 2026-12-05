"""Tenant-isolated audit run lookup endpoints."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict

from src.core.audit_runtime import resolve_runtime_tenant_id
from src.core.security import AuthPrincipal, require_tenant_principal
from src.db import SqlAlchemyUnitOfWork

router = APIRouter(prefix="/audit", tags=["Audit"])


class AuditRunResponse(BaseModel):
    """Sanitized tenant-isolated calculation audit run record."""

    model_config = ConfigDict(frozen=True)

    audit_id: str
    tenant_id: str
    engine_name: str
    engine_version: str
    config_version: str
    input_digest_sha256: str
    as_of_date: date
    status: str
    request_id: Optional[str] = None
    subject_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    outputs_json: dict[str, Any]
    recorded_at_utc: datetime


@router.get(
    "/runs/{audit_id}",
    response_model=AuditRunResponse,
    summary="Fetch one calculation audit run strictly within caller tenant",
)
async def get_audit_run(
    audit_id: str,
    request: Request,
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> AuditRunResponse:
    """Return one audit record owned by the caller's tenant, or 404 if absent/cross-tenant."""
    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is None:
        raise HTTPException(status_code=503, detail="Audit ledger database is not configured.")
    tenant_id = resolve_runtime_tenant_id(request)

    def _fetch():  # type: ignore[no-untyped-def]
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            return uow.audit_ledger.get_run(tenant_id=tenant_id, audit_id=audit_id)

    rec = await anyio.to_thread.run_sync(_fetch)
    if rec is None:
        raise HTTPException(status_code=404, detail="Audit run not found.")
    return AuditRunResponse(
        audit_id=rec.audit_id,
        tenant_id=rec.tenant_id,
        engine_name=rec.engine_name,
        engine_version=rec.engine_version,
        config_version=rec.config_version,
        input_digest_sha256=rec.input_digest_sha256,
        as_of_date=rec.as_of_date,
        status=rec.status.value,
        request_id=rec.request_id,
        subject_id=rec.subject_id,
        idempotency_key=rec.idempotency_key,
        outputs_json=rec.outputs_json,
        recorded_at_utc=rec.recorded_at_utc,
    )


@router.get(
    "/runs",
    response_model=list[AuditRunResponse],
    summary="List calculation audit runs matching input SHA-256 digest within caller tenant",
)
async def list_audit_runs(
    request: Request,
    input_digest_sha256: str = Query(..., min_length=64, max_length=64),
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> list[AuditRunResponse]:
    """List tenant-scoped audit records matching canonical SHA-256 payload digest."""
    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is None:
        raise HTTPException(status_code=503, detail="Audit ledger database is not configured.")
    tenant_id = resolve_runtime_tenant_id(request)

    def _list():  # type: ignore[no-untyped-def]
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            return uow.audit_ledger.list_runs_by_input_digest(
                tenant_id=tenant_id, digest=input_digest_sha256
            )

    rows = await anyio.to_thread.run_sync(_list)
    return [
        AuditRunResponse(
            audit_id=r.audit_id,
            tenant_id=r.tenant_id,
            engine_name=r.engine_name,
            engine_version=r.engine_version,
            config_version=r.config_version,
            input_digest_sha256=r.input_digest_sha256,
            as_of_date=r.as_of_date,
            status=r.status.value,
            request_id=r.request_id,
            subject_id=r.subject_id,
            idempotency_key=r.idempotency_key,
            outputs_json=r.outputs_json,
            recorded_at_utc=r.recorded_at_utc,
        )
        for r in rows
    ]
