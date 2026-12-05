"""Runtime bridge wiring FastAPI engine endpoints to tenant-isolated audit & idempotency."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Optional, TypeVar

import anyio
from fastapi import HTTPException, Request, Response
from sqlalchemy.exc import SQLAlchemyError

from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    IdempotencyConflictError,
    PersistenceValidationError,
    compute_canonical_payload_digest,
)
from src.core.security import AuthPrincipal
from src.db import SqlAlchemyUnitOfWork

T = TypeVar("T")


def resolve_runtime_tenant_id(http_request: Request) -> str:
    """Resolve authenticated tenant scope; fail closed with 403 when auth is required without tenant_id."""
    mode: str = getattr(http_request.app.state, "auth_enforcement_mode", "disabled")
    principal: Optional[AuthPrincipal] = getattr(http_request.state, "principal", None)
    tenant = (
        principal.tenant_id.strip()
        if principal is not None and isinstance(principal.tenant_id, str)
        else ""
    )
    if mode == "required":
        if not tenant:
            raise HTTPException(
                status_code=403,
                detail="Authenticated principal missing required tenant_id claim.",
            )
        return tenant
    return tenant or "default"


def extract_idempotency_key(
    http_request: Request,
    *,
    body_key: Optional[str] = None,
) -> Optional[str]:
    """Validate and reconcile optional `Idempotency-Key` header against body `idempotency_key`."""
    raw_header = http_request.headers.get("Idempotency-Key")
    header_key: Optional[str] = None
    if raw_header is not None:
        stripped = raw_header.strip()
        if not stripped or len(stripped) > 128:
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key header must be 1..128 non-whitespace characters.",
            )
        header_key = stripped

    clean_body: Optional[str] = None
    if body_key is not None:
        clean_body = body_key.strip() or None

    if header_key is not None and clean_body is not None and header_key != clean_body:
        raise HTTPException(
            status_code=422,
            detail="Idempotency-Key header does not match request body idempotency_key.",
        )
    return header_key or clean_body


def execute_audited_endpoint(
    *,
    http_request: Request,
    http_response: Response,
    request_payload: Any,
    engine_name: str,
    engine_version: str,
    config_version: str,
    as_of_date: date,
    run_fn: Callable[[], T],
    status_extractor: Callable[[T], AuditRunStatus],
    summary_extractor: Callable[[T], dict[str, Any]],
    subject_extractor: Optional[Callable[[T], Optional[str]]] = None,
    subject_id: Optional[str] = None,
    body_idempotency_key: Optional[str] = None,
) -> T:
    """Execute a pure engine endpoint and persist a tenant-isolated audit run when DB is active."""
    session_factory = getattr(http_request.app.state, "db_session_factory", None)
    idempotency_key = extract_idempotency_key(
        http_request, body_key=body_idempotency_key
    )
    if session_factory is None:
        return run_fn()

    tenant_id = resolve_runtime_tenant_id(http_request)
    principal: Optional[AuthPrincipal] = getattr(http_request.state, "principal", None)
    request_id: Optional[str] = getattr(http_request.state, "request_id", None)
    input_digest = compute_canonical_payload_digest(request_payload)

    # Fail fast with 409 before executing engine work when idempotency_key already conflicts.
    if idempotency_key is not None:
        try:
            with SqlAlchemyUnitOfWork(session_factory) as pre_uow:
                # Re-use record_run idempotency check only when pre-existing mismatch exists
                from sqlalchemy import select
                from src.db.models import CalculationAuditRunORM

                existing = pre_uow._session.execute(  # type: ignore[union-attr]
                    select(CalculationAuditRunORM).where(
                        CalculationAuditRunORM.tenant_id == tenant_id,
                        CalculationAuditRunORM.engine_name == engine_name,
                        CalculationAuditRunORM.idempotency_key == idempotency_key,
                    )
                ).scalar_one_or_none()
                if existing is not None and existing.input_digest_sha256 != input_digest:
                    raise HTTPException(
                        status_code=409,
                        detail=f"Idempotency-Key {idempotency_key!r} reused with mismatched request payload.",
                    )
        except HTTPException:
            raise
        except SQLAlchemyError as exc:
            raise HTTPException(
                status_code=503,
                detail="Audit ledger database unavailable.",
            ) from exc

    result = run_fn()
    resolved_subject = (
        subject_extractor(result) if subject_extractor is not None else subject_id
    )
    audit_record = CalculationAuditRecord(
        tenant_id=tenant_id,
        engine_name=engine_name,
        engine_version=engine_version,
        config_version=config_version,
        input_digest_sha256=input_digest,
        as_of_date=as_of_date,
        status=status_extractor(result),
        request_id=request_id,
        subject_id=resolved_subject,
        idempotency_key=idempotency_key,
        outputs_json={
            **summary_extractor(result),
            "actor_subject": principal.subject if principal is not None else None,
        },
    )
    try:
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            saved = uow.audit_ledger.record_run(audit_record)
            uow.commit()
    except IdempotencyConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (PersistenceValidationError, SQLAlchemyError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Unable to persist calculation audit record.",
        ) from exc

    http_response.headers["X-Audit-ID"] = saved.audit_id
    return result


async def execute_audited_endpoint_async(**kwargs: Any) -> Any:
    """Async-safe wrapper offloading synchronous engine + SQLAlchemy UoW work off the event loop."""
    return await anyio.to_thread.run_sync(lambda: execute_audited_endpoint(**kwargs))
