"""Runtime bridge wiring FastAPI engine endpoints to tenant-isolated audit & idempotency."""

from __future__ import annotations

from datetime import date
import logging
from typing import Any, Callable, Optional, TypeVar

import anyio
from fastapi import HTTPException, Request, Response
from opentelemetry import trace
from sqlalchemy.exc import SQLAlchemyError

from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    IdempotencyConflictError,
    PersistenceValidationError,
    compute_canonical_payload_digest,
    require_non_empty_tenant_id,
)
from src.core.security import AuthPrincipal
from src.db import SqlAlchemyUnitOfWork

T = TypeVar("T")
logger = logging.getLogger("wealthvault.persistence")


def _tracer() -> trace.Tracer:
    return trace.get_tracer("wealthvault.api")


def resolve_runtime_tenant_id(http_request: Request) -> str:
    """Resolve authenticated tenant scope; fail closed with 403 when auth is active without tenant_id."""
    mode: str = getattr(http_request.app.state, "auth_enforcement_mode", "disabled")
    principal: Optional[AuthPrincipal] = getattr(http_request.state, "principal", None)
    raw_tenant = (
        principal.tenant_id
        if principal is not None and isinstance(principal.tenant_id, str)
        else ""
    )
    if mode == "required" or (principal is not None and principal.is_authenticated):
        try:
            return require_non_empty_tenant_id(raw_tenant)
        except PersistenceValidationError as exc:
            raise HTTPException(
                status_code=403,
                detail="Authenticated principal missing valid tenant_id claim.",
            ) from exc
    if raw_tenant.strip():
        try:
            return require_non_empty_tenant_id(raw_tenant)
        except PersistenceValidationError as exc:
            raise HTTPException(
                status_code=403,
                detail="Invalid tenant_id claim.",
            ) from exc
    return "default"


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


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
        if not stripped or len(stripped) > 128 or _has_control_chars(stripped):
            raise HTTPException(
                status_code=422,
                detail="Idempotency-Key header must be 1..128 safe printable characters.",
            )
        header_key = stripped

    clean_body: Optional[str] = None
    if body_key is not None:
        stripped_body = body_key.strip()
        if stripped_body:
            if len(stripped_body) > 128 or _has_control_chars(stripped_body):
                raise HTTPException(
                    status_code=422,
                    detail="idempotency_key must be 1..128 safe printable characters.",
                )
            clean_body = stripped_body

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
    with _tracer().start_as_current_span(f"wealthvault.engine.{engine_name}") as span:
        span.set_attribute("wealthvault.engine_name", engine_name)
        span.set_attribute("wealthvault.engine_version", engine_version)
        span.set_attribute("wealthvault.as_of_date", as_of_date.isoformat())
        span.set_attribute("wealthvault.persistence_enabled", session_factory is not None)

        if session_factory is None:
            return run_fn()

        tenant_id = resolve_runtime_tenant_id(http_request)
        span.set_attribute("wealthvault.tenant_id", tenant_id)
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
                logger.warning(
                    "db_precheck_unavailable engine=%s tenant_id=%s error_type=%s",
                    engine_name,
                    tenant_id,
                    type(exc).__name__,
                )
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
            logger.warning(
                "db_audit_write_unavailable engine=%s tenant_id=%s error_type=%s",
                engine_name,
                tenant_id,
                type(exc).__name__,
            )
            raise HTTPException(
                status_code=503,
                detail="Unable to persist calculation audit record.",
            ) from exc

        http_response.headers["X-Audit-ID"] = saved.audit_id
        span.set_attribute("wealthvault.audit_id", saved.audit_id)
        return result


async def run_tenant_db_operation(
    http_request: Request,
    *,
    operation_name: str,
    unavailable_detail: str,
    work: Callable[[SqlAlchemyUnitOfWork, str], T],
) -> T:
    """Execute one tenant-scoped UoW DB action off the event loop with consistent 409/503 mapping."""
    session_factory = getattr(http_request.app.state, "db_session_factory", None)
    if session_factory is None:
        raise HTTPException(status_code=503, detail=unavailable_detail)
    tenant_id = resolve_runtime_tenant_id(http_request)

    def _run_sync() -> T:
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            return work(uow, tenant_id)

    with _tracer().start_as_current_span(f"wealthvault.db.{operation_name}") as span:
        span.set_attribute("wealthvault.operation", operation_name)
        span.set_attribute("wealthvault.tenant_id", tenant_id)
        try:
            return await anyio.to_thread.run_sync(_run_sync)
        except PersistenceValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except SQLAlchemyError as exc:
            logger.warning(
                "db_operation_unavailable operation=%s tenant_id=%s error_type=%s",
                operation_name,
                tenant_id,
                type(exc).__name__,
            )
            raise HTTPException(status_code=503, detail=unavailable_detail) from exc


async def execute_audited_endpoint_async(**kwargs: Any) -> Any:
    """Async-safe wrapper offloading synchronous engine + SQLAlchemy UoW work off the event loop."""
    return await anyio.to_thread.run_sync(lambda: execute_audited_endpoint(**kwargs))
