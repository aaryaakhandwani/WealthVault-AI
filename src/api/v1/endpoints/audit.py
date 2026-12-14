"""Tenant-isolated audit run lookup endpoints."""

from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.api.openapi import (
    TENANT_LIST_RESPONSES,
    TENANT_READ_RESPONSES,
    TENANT_WRITE_RESPONSES,
)
from src.core.audit_runtime import run_tenant_db_operation
from src.core.persistence import (
    ChurnStateSnapshot,
    InputSnapshotRecord,
    compute_canonical_payload_digest,
)
from src.core.security import AuthPrincipal, require_tenant_principal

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
    responses=TENANT_READ_RESPONSES,
    summary="Fetch one calculation audit run strictly within caller tenant",
)
async def get_audit_run(
    request: Request,
    audit_id: str = Path(..., min_length=1, max_length=64),
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> AuditRunResponse:
    """Return one audit record owned by the caller's tenant, or 404 if absent/cross-tenant."""
    cleaned_audit_id = audit_id.strip()
    if not cleaned_audit_id:
        raise HTTPException(status_code=422, detail="audit_id must be non-empty.")
    rec = await run_tenant_db_operation(
        request,
        operation_name="get_audit_run",
        unavailable_detail="Audit ledger database is not configured or unavailable.",
        work=lambda uow, tenant_id: uow.audit_ledger.get_run(
            tenant_id=tenant_id, audit_id=cleaned_audit_id
        ),
    )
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
    responses=TENANT_LIST_RESPONSES,
    summary="List calculation audit runs matching input SHA-256 digest within caller tenant",
)
async def list_audit_runs(
    request: Request,
    input_digest_sha256: str = Query(..., min_length=64, max_length=64, pattern="^[0-9a-fA-F]{64}$"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100_000),
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> list[AuditRunResponse]:
    """List tenant-scoped audit records matching canonical SHA-256 payload digest."""
    normalized_digest = input_digest_sha256.lower()
    rows = await run_tenant_db_operation(
        request,
        operation_name="list_audit_runs",
        unavailable_detail="Audit ledger database is not configured or unavailable.",
        work=lambda uow, tenant_id: uow.audit_ledger.list_runs_by_input_digest(
            tenant_id=tenant_id,
            digest=normalized_digest,
            limit=limit,
            offset=offset,
        ),
    )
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


_MAX_JSON_PAYLOAD_DEPTH = 12


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _clean_printable_token(value: str, *, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be non-empty.")
    if _has_control_chars(cleaned):
        raise ValueError(f"{field_name} contains disallowed control characters.")
    return cleaned


def _validate_finite_json_value(value: Any, *, depth: int = 0) -> None:
    if depth > _MAX_JSON_PAYLOAD_DEPTH:
        raise ValueError(
            f"normalized_payload_json nesting depth cannot exceed {_MAX_JSON_PAYLOAD_DEPTH}."
        )
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("normalized_payload_json cannot contain NUL (\\x00) bytes.")
        return
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(
            "normalized_payload_json cannot contain non-finite floats (NaN or Infinity)."
        )
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ValueError("normalized_payload_json keys must be strings.")
            if "\x00" in k:
                raise ValueError("normalized_payload_json keys cannot contain NUL (\\x00) bytes.")
            _validate_finite_json_value(v, depth=depth + 1)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _validate_finite_json_value(item, depth=depth + 1)


class InputSnapshotCreateRequest(BaseModel):
    """Immutable versioned point-in-time input snapshot payload."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "entity_id": "TCS",
                "source_domain": "FINANCIAL_STATEMENT",
                "period_end": "2026-03-31",
                "available_as_of": "2026-04-15",
                "statement_basis": "CONSOLIDATED",
                "restatement_sequence": 0,
                "normalized_payload_json": {"revenue_crore": 250000.0},
            }
        },
    )

    entity_id: str = Field(..., min_length=1, max_length=64)
    source_domain: str = Field(..., min_length=1, max_length=64)
    period_end: date
    available_as_of: date
    statement_basis: str = Field(..., min_length=1, max_length=32)
    restatement_sequence: int = Field(default=0, ge=0)
    normalized_payload_json: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_pit_and_payload(self) -> "InputSnapshotCreateRequest":
        for attr in ("entity_id", "source_domain", "statement_basis"):
            setattr(self, attr, _clean_printable_token(getattr(self, attr), field_name=attr))
        if self.available_as_of < self.period_end:
            raise ValueError("available_as_of cannot predate period_end.")
        if len(self.normalized_payload_json) > 2000:
            raise ValueError("normalized_payload_json cannot exceed 2000 keys.")
        _validate_finite_json_value(self.normalized_payload_json)
        return self


class InputSnapshotResponse(BaseModel):
    """Tenant-isolated point-in-time input snapshot response."""

    model_config = ConfigDict(frozen=True)

    snapshot_id: str
    tenant_id: str
    entity_id: str
    source_domain: str
    period_end: date
    available_as_of: date
    statement_basis: str
    restatement_sequence: int
    payload_digest_sha256: str
    normalized_payload_json: dict[str, Any]
    created_at_utc: datetime


@router.post(
    "/input-snapshots",
    response_model=InputSnapshotResponse,
    status_code=status.HTTP_201_CREATED,
    responses=TENANT_WRITE_RESPONSES,
    summary="Persist an immutable tenant-scoped point-in-time input snapshot",
)
async def create_input_snapshot(
    payload: InputSnapshotCreateRequest,
    request: Request,
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> InputSnapshotResponse:
    """Persist a versioned PIT input snapshot scoped to the caller's tenant."""
    digest = compute_canonical_payload_digest(payload.normalized_payload_json)

    def _save(uow, tenant_id: str) -> InputSnapshotRecord:  # type: ignore[no-untyped-def]
        rec = InputSnapshotRecord(
            tenant_id=tenant_id,
            entity_id=payload.entity_id,
            source_domain=payload.source_domain,
            period_end=payload.period_end,
            available_as_of=payload.available_as_of,
            statement_basis=payload.statement_basis,
            restatement_sequence=payload.restatement_sequence,
            payload_digest_sha256=digest,
            normalized_payload_json=dict(payload.normalized_payload_json),
        )
        uow.input_snapshots.save_snapshot(rec)
        uow.commit()
        return rec

    record = await run_tenant_db_operation(
        request,
        operation_name="create_input_snapshot",
        unavailable_detail="Audit ledger database is not configured or unavailable.",
        work=_save,
    )

    return InputSnapshotResponse(
        snapshot_id=record.snapshot_id,
        tenant_id=record.tenant_id,
        entity_id=record.entity_id,
        source_domain=record.source_domain,
        period_end=record.period_end,
        available_as_of=record.available_as_of,
        statement_basis=record.statement_basis,
        restatement_sequence=record.restatement_sequence,
        payload_digest_sha256=record.payload_digest_sha256,
        normalized_payload_json=record.normalized_payload_json,
        created_at_utc=record.created_at_utc,
    )


@router.get(
    "/input-snapshots/resolve",
    response_model=InputSnapshotResponse,
    responses=TENANT_READ_RESPONSES,
    summary="Resolve latest non-leaking restatement strictly within caller tenant",
)
async def resolve_input_snapshot(
    request: Request,
    entity_id: str = Query(..., min_length=1, max_length=64),
    source_domain: str = Query(..., min_length=1, max_length=64),
    period_end: date = Query(...),
    statement_basis: str = Query(..., min_length=1, max_length=32),
    as_of_date: date = Query(...),
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> InputSnapshotResponse:
    """Resolve latest restatement with `available_as_of <= as_of_date` inside caller tenant."""
    cleaned_entity = entity_id.strip()
    cleaned_domain = source_domain.strip()
    cleaned_basis = statement_basis.strip()
    if (
        not cleaned_entity
        or not cleaned_domain
        or not cleaned_basis
        or any(_has_control_chars(v) for v in (cleaned_entity, cleaned_domain, cleaned_basis))
    ):
        raise HTTPException(
            status_code=422,
            detail="entity_id, source_domain, and statement_basis must be clean non-empty strings.",
        )
    rec = await run_tenant_db_operation(
        request,
        operation_name="resolve_input_snapshot",
        unavailable_detail="Audit ledger database is not configured or unavailable.",
        work=lambda uow, tenant_id: uow.input_snapshots.resolve_point_in_time(
            tenant_id=tenant_id,
            entity_id=cleaned_entity,
            source_domain=cleaned_domain,
            period_end=period_end,
            statement_basis=cleaned_basis,
            as_of_date=as_of_date,
        ),
    )
    if rec is None:
        raise HTTPException(
            status_code=404,
            detail="No point-in-time input snapshot found on or before as_of_date.",
        )
    return InputSnapshotResponse(
        snapshot_id=rec.snapshot_id,
        tenant_id=rec.tenant_id,
        entity_id=rec.entity_id,
        source_domain=rec.source_domain,
        period_end=rec.period_end,
        available_as_of=rec.available_as_of,
        statement_basis=rec.statement_basis,
        restatement_sequence=rec.restatement_sequence,
        payload_digest_sha256=rec.payload_digest_sha256,
        normalized_payload_json=rec.normalized_payload_json,
        created_at_utc=rec.created_at_utc,
    )


class ChurnStateCreateRequest(BaseModel):
    """Point-in-time churn state persistence request."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "entity_id": "GLD",
                "engine_name": "gold_decision",
                "decision_score": 0.78,
                "recommendation": "BUY",
                "evaluated_on": "2026-05-01",
                "last_sell_on": None,
                "subject_id": "GLD",
                "audit_id": None,
            }
        },
    )

    entity_id: str = Field(..., min_length=1, max_length=64)
    engine_name: str = Field(..., min_length=1, max_length=64)
    decision_score: float
    recommendation: str = Field(..., min_length=1, max_length=32)
    evaluated_on: date
    last_sell_on: Optional[date] = None
    subject_id: Optional[str] = Field(default=None, max_length=128)
    audit_id: Optional[str] = Field(default=None, max_length=36)

    @model_validator(mode="after")
    def validate_churn_fields(self) -> "ChurnStateCreateRequest":
        if isinstance(self.decision_score, bool) or not math.isfinite(self.decision_score):
            raise ValueError("decision_score must be finite.")
        if self.last_sell_on is not None and self.last_sell_on > self.evaluated_on:
            raise ValueError("last_sell_on cannot be after evaluated_on.")
        for attr in ("entity_id", "engine_name", "recommendation"):
            setattr(self, attr, _clean_printable_token(getattr(self, attr), field_name=attr))
        for opt_attr in ("subject_id", "audit_id"):
            raw_opt = getattr(self, opt_attr)
            if raw_opt is not None:
                setattr(self, opt_attr, _clean_printable_token(raw_opt, field_name=opt_attr))
        return self


class ChurnStateResponse(BaseModel):
    """Tenant-isolated point-in-time churn state response."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    entity_id: str
    engine_name: str
    decision_score: float
    recommendation: str
    evaluated_on: date
    last_sell_on: Optional[date] = None
    subject_id: Optional[str] = None
    audit_id: Optional[str] = None


@router.post(
    "/churn-states",
    response_model=ChurnStateResponse,
    status_code=status.HTTP_201_CREATED,
    responses=TENANT_WRITE_RESPONSES,
    summary="Save a tenant-scoped point-in-time churn state snapshot",
)
async def save_churn_state(
    payload: ChurnStateCreateRequest,
    request: Request,
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> ChurnStateResponse:
    """Persist or update churn control state for `(tenant_id, entity_id, engine_name, evaluated_on)`."""

    def _save(uow, tenant_id: str) -> ChurnStateSnapshot:  # type: ignore[no-untyped-def]
        item = ChurnStateSnapshot(
            tenant_id=tenant_id,
            entity_id=payload.entity_id,
            engine_name=payload.engine_name,
            decision_score=float(payload.decision_score),
            recommendation=payload.recommendation,
            evaluated_on=payload.evaluated_on,
            last_sell_on=payload.last_sell_on,
            subject_id=payload.subject_id,
            audit_id=payload.audit_id,
        )
        uow.churn_states.save_state(item)
        uow.commit()
        return item

    snap = await run_tenant_db_operation(
        request,
        operation_name="save_churn_state",
        unavailable_detail="Audit ledger database is not configured or unavailable.",
        work=_save,
    )
    return ChurnStateResponse(
        tenant_id=snap.tenant_id,
        entity_id=snap.entity_id,
        engine_name=snap.engine_name,
        decision_score=snap.decision_score,
        recommendation=snap.recommendation,
        evaluated_on=snap.evaluated_on,
        last_sell_on=snap.last_sell_on,
        subject_id=snap.subject_id,
        audit_id=snap.audit_id,
    )


@router.get(
    "/churn-states/latest",
    response_model=ChurnStateResponse,
    responses=TENANT_READ_RESPONSES,
    summary="Fetch latest point-in-time churn state strictly within caller tenant",
)
async def get_latest_churn_state(
    request: Request,
    entity_id: str = Query(..., min_length=1, max_length=64),
    engine_name: str = Query(..., min_length=1, max_length=64),
    as_of_date: Optional[date] = Query(default=None),
    _principal: AuthPrincipal = Depends(require_tenant_principal),
) -> ChurnStateResponse:
    """Fetch latest churn state with `evaluated_on <= as_of_date` inside caller tenant."""
    cleaned_entity = entity_id.strip()
    cleaned_engine = engine_name.strip()
    if (
        not cleaned_entity
        or not cleaned_engine
        or _has_control_chars(cleaned_entity)
        or _has_control_chars(cleaned_engine)
    ):
        raise HTTPException(
            status_code=422,
            detail="entity_id and engine_name must be clean non-empty strings.",
        )
    snap = await run_tenant_db_operation(
        request,
        operation_name="get_latest_churn_state",
        unavailable_detail="Audit ledger database is not configured or unavailable.",
        work=lambda uow, tenant_id: uow.churn_states.get_latest_state(
            tenant_id=tenant_id,
            entity_id=cleaned_entity,
            engine_name=cleaned_engine,
            as_of_date=as_of_date,
        ),
    )
    if snap is None:
        raise HTTPException(status_code=404, detail="No churn state snapshot found.")
    return ChurnStateResponse(
        tenant_id=snap.tenant_id,
        entity_id=snap.entity_id,
        engine_name=snap.engine_name,
        decision_score=snap.decision_score,
        recommendation=snap.recommendation,
        evaluated_on=snap.evaluated_on,
        last_sell_on=snap.last_sell_on,
        subject_id=snap.subject_id,
        audit_id=snap.audit_id,
    )
