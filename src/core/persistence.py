"""Tenant-isolated persistence, audit digest, idempotency, and Unit-of-Work contracts.

Defines storage-agnostic protocols and canonical SHA-256 payload hashing aligned with:
- Tenant isolation from day one (`tenant_id` mandatory on every read and write; zero shared cross-tenant reads)
- `FINANCE ENGINE V1` Sections 15 & 20.1-20.2 (provenance, restatement & PIT traceability)
- `wealth_vault_app_modified).pdf` Section 8.1 Step 11 (Audit Trail)
- Equity (§7.2), Mutual Fund (§16.5), and Smart Liquidation (§18) churn-control lookups
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Optional, Protocol, runtime_checkable
from uuid import uuid4

from pydantic import BaseModel


class PersistenceValidationError(ValueError):
    """Raised when tenant scoping or immutable snapshot constraints are violated."""


class IdempotencyConflictError(PersistenceValidationError):
    """Raised when an idempotency_key is reused with a different canonical input digest."""


class AuditRunStatus(str, Enum):
    """Lifecycle outcome of a quantitative engine calculation run."""

    SUCCEEDED = "SUCCEEDED"
    REJECTED = "REJECTED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    PARTIAL = "PARTIAL"


def require_non_empty_tenant_id(tenant_id: Any) -> str:
    """Enforce mandatory non-empty `tenant_id` (<= 64 chars, no control chars) across tenant operations."""
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise PersistenceValidationError("tenant_id must be a non-empty string.")
    cleaned = tenant_id.strip()
    if len(cleaned) > 64:
        raise PersistenceValidationError("tenant_id cannot exceed 64 characters.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise PersistenceValidationError("tenant_id contains disallowed control characters.")
    return cleaned


def validate_pagination_bounds(limit: Optional[int], offset: int) -> tuple[Optional[int], int]:
    """Validate optional bounded pagination parameters."""
    if offset < 0:
        raise PersistenceValidationError("offset must be non-negative.")
    if limit is not None and limit <= 0:
        raise PersistenceValidationError("limit must be a positive integer.")
    return limit, offset


def _require_non_empty_field(
    value: Any,
    *,
    field_name: str,
    max_length: Optional[int] = None,
) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PersistenceValidationError(f"{field_name} must be a non-empty string.")
    cleaned = value.strip()
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise PersistenceValidationError(f"{field_name} contains disallowed control characters.")
    if max_length is not None and len(cleaned) > max_length:
        raise PersistenceValidationError(f"{field_name} cannot exceed {max_length} characters.")
    return cleaned


def _require_sha256_hex(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise PersistenceValidationError(f"{field_name} must be a 64-character hex string.")
    cleaned = value.strip().lower()
    if len(cleaned) != 64 or any(ch not in "0123456789abcdef" for ch in cleaned):
        raise PersistenceValidationError(
            f"{field_name} must be a 64-character hexadecimal SHA-256 digest."
        )
    return cleaned


def _reject_nul_in_json(value: Any, *, field_name: str) -> None:
    if isinstance(value, str):
        if "\x00" in value:
            raise PersistenceValidationError(
                f"{field_name} cannot contain NUL (\\x00) characters."
            )
    elif isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and "\x00" in k:
                raise PersistenceValidationError(
                    f"{field_name} keys cannot contain NUL (\\x00) characters."
                )
            _reject_nul_in_json(v, field_name=field_name)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_nul_in_json(item, field_name=field_name)


def _require_finite_float(value: Any, *, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PersistenceValidationError(f"{field_name} must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        raise PersistenceValidationError(f"{field_name} must be finite, got {value!r}.")
    return 0.0 if num == 0.0 else num


def _canonicalize_for_json(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _canonicalize_for_json(value.model_dump(mode="json"))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {
            str(k): _canonicalize_for_json(v)
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, (list, tuple)):
        return [_canonicalize_for_json(v) for v in value]
    return value


def compute_canonical_payload_digest(payload: Any) -> str:
    """Compute a deterministic lowercase SHA-256 hex digest for canonical payloads."""
    normalized = _canonicalize_for_json(payload)
    try:
        encoded = json.dumps(
            normalized,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise PersistenceValidationError(
            f"Canonical payload cannot contain non-finite floats or non-JSON values: {exc}"
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class CalculationAuditRecord:
    """Immutable tenant-isolated calculation-run provenance record (`Step 11 Audit Trail`)."""

    tenant_id: str
    engine_name: str
    engine_version: str
    config_version: str
    input_digest_sha256: str
    as_of_date: date
    status: AuditRunStatus
    request_id: Optional[str] = None
    subject_id: Optional[str] = None
    idempotency_key: Optional[str] = None
    outputs_json: dict[str, Any] = field(default_factory=dict)
    audit_id: str = field(default_factory=lambda: str(uuid4()))
    recorded_at_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", require_non_empty_tenant_id(self.tenant_id))
        object.__setattr__(
            self, "audit_id", _require_non_empty_field(self.audit_id, field_name="audit_id", max_length=36)
        )
        object.__setattr__(
            self, "engine_name", _require_non_empty_field(self.engine_name, field_name="engine_name", max_length=64)
        )
        object.__setattr__(
            self,
            "engine_version",
            _require_non_empty_field(self.engine_version, field_name="engine_version", max_length=64),
        )
        object.__setattr__(
            self,
            "config_version",
            _require_non_empty_field(self.config_version, field_name="config_version", max_length=64),
        )
        object.__setattr__(
            self,
            "input_digest_sha256",
            _require_sha256_hex(self.input_digest_sha256, field_name="input_digest_sha256"),
        )
        if self.request_id is not None:
            object.__setattr__(
                self,
                "request_id",
                _require_non_empty_field(self.request_id, field_name="request_id", max_length=64),
            )
        if self.subject_id is not None:
            object.__setattr__(
                self,
                "subject_id",
                _require_non_empty_field(self.subject_id, field_name="subject_id", max_length=128),
            )
        if self.idempotency_key is not None:
            object.__setattr__(
                self,
                "idempotency_key",
                _require_non_empty_field(
                    self.idempotency_key, field_name="idempotency_key", max_length=128
                ),
            )
        _reject_nul_in_json(self.outputs_json, field_name="outputs_json")
        compute_canonical_payload_digest(self.outputs_json)


@dataclass(frozen=True)
class ChurnStateSnapshot:
    """Tenant-isolated point-in-time recommendation & score snapshot for churn control."""

    tenant_id: str
    entity_id: str
    engine_name: str
    decision_score: float
    recommendation: str
    evaluated_on: date
    last_sell_on: Optional[date] = None
    subject_id: Optional[str] = None
    audit_id: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", require_non_empty_tenant_id(self.tenant_id))
        object.__setattr__(
            self,
            "entity_id",
            _require_non_empty_field(self.entity_id, field_name="entity_id", max_length=64),
        )
        object.__setattr__(
            self,
            "engine_name",
            _require_non_empty_field(self.engine_name, field_name="engine_name", max_length=64),
        )
        object.__setattr__(
            self,
            "recommendation",
            _require_non_empty_field(
                self.recommendation, field_name="recommendation", max_length=32
            ),
        )
        object.__setattr__(
            self,
            "decision_score",
            _require_finite_float(self.decision_score, field_name="decision_score"),
        )
        if self.subject_id is not None:
            object.__setattr__(
                self,
                "subject_id",
                _require_non_empty_field(self.subject_id, field_name="subject_id", max_length=128),
            )
        if self.audit_id is not None:
            object.__setattr__(
                self,
                "audit_id",
                _require_non_empty_field(self.audit_id, field_name="audit_id", max_length=36),
            )
        if self.last_sell_on is not None and self.last_sell_on > self.evaluated_on:
            raise PersistenceValidationError("last_sell_on cannot be after evaluated_on.")


@dataclass(frozen=True)
class InputSnapshotRecord:
    """Immutable tenant-isolated point-in-time filing/market input snapshot."""

    tenant_id: str
    entity_id: str
    source_domain: str
    period_end: date
    available_as_of: date
    statement_basis: str
    restatement_sequence: int
    payload_digest_sha256: str
    normalized_payload_json: dict[str, Any] = field(default_factory=dict)
    snapshot_id: str = field(default_factory=lambda: str(uuid4()))
    created_at_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", require_non_empty_tenant_id(self.tenant_id))
        object.__setattr__(
            self,
            "snapshot_id",
            _require_non_empty_field(self.snapshot_id, field_name="snapshot_id", max_length=36),
        )
        object.__setattr__(
            self,
            "entity_id",
            _require_non_empty_field(self.entity_id, field_name="entity_id", max_length=64),
        )
        object.__setattr__(
            self,
            "source_domain",
            _require_non_empty_field(
                self.source_domain, field_name="source_domain", max_length=64
            ),
        )
        object.__setattr__(
            self,
            "statement_basis",
            _require_non_empty_field(
                self.statement_basis, field_name="statement_basis", max_length=32
            ),
        )
        if not isinstance(self.period_end, date) or isinstance(self.period_end, datetime):
            raise PersistenceValidationError("period_end must be a date.")
        if not isinstance(self.available_as_of, date) or isinstance(self.available_as_of, datetime):
            raise PersistenceValidationError("available_as_of must be a date.")
        if isinstance(self.restatement_sequence, bool) or self.restatement_sequence < 0:
            raise PersistenceValidationError("restatement_sequence must be non-negative.")
        if self.available_as_of < self.period_end:
            raise PersistenceValidationError("available_as_of cannot predate period_end.")
        object.__setattr__(
            self,
            "payload_digest_sha256",
            _require_sha256_hex(self.payload_digest_sha256, field_name="payload_digest_sha256"),
        )
        _reject_nul_in_json(self.normalized_payload_json, field_name="normalized_payload_json")
        compute_canonical_payload_digest(self.normalized_payload_json)


@dataclass(frozen=True)
class PortfolioSnapshotRecord:
    """Tenant-isolated portfolio valuation & construction target snapshot."""

    tenant_id: str
    portfolio_id: str
    snapshot_date: date
    total_value_inr: float
    net_external_flow_inr: Optional[float] = None
    target_weights_json: dict[str, float] = field(default_factory=dict)
    turnover: Optional[float] = None
    audit_id: Optional[str] = None
    portfolio_snapshot_id: str = field(default_factory=lambda: str(uuid4()))

    def __post_init__(self) -> None:
        object.__setattr__(self, "tenant_id", require_non_empty_tenant_id(self.tenant_id))
        object.__setattr__(
            self,
            "portfolio_snapshot_id",
            _require_non_empty_field(
                self.portfolio_snapshot_id, field_name="portfolio_snapshot_id", max_length=36
            ),
        )
        object.__setattr__(
            self,
            "portfolio_id",
            _require_non_empty_field(self.portfolio_id, field_name="portfolio_id", max_length=64),
        )
        if self.audit_id is not None:
            object.__setattr__(
                self,
                "audit_id",
                _require_non_empty_field(self.audit_id, field_name="audit_id", max_length=36),
            )
        total = _require_finite_float(self.total_value_inr, field_name="total_value_inr")
        if total < 0.0:
            raise PersistenceValidationError("total_value_inr cannot be negative.")
        object.__setattr__(self, "total_value_inr", total)
        if self.net_external_flow_inr is not None:
            object.__setattr__(
                self,
                "net_external_flow_inr",
                _require_finite_float(
                    self.net_external_flow_inr, field_name="net_external_flow_inr"
                ),
            )
        if self.turnover is not None:
            object.__setattr__(
                self, "turnover", _require_finite_float(self.turnover, field_name="turnover")
            )
        cleaned_weights = {
            _require_non_empty_field(k, field_name="target_weights_json key"): _require_finite_float(
                v, field_name=f"target_weights_json[{k!r}]"
            )
            for k, v in self.target_weights_json.items()
        }
        object.__setattr__(self, "target_weights_json", cleaned_weights)


@runtime_checkable
class AuditLedgerRepository(Protocol):
    """Repository protocol for append-only tenant-isolated calculation audit ledgers."""

    def record_run(self, record: CalculationAuditRecord) -> CalculationAuditRecord:
        """Append (or idempotently resolve) a `CalculationAuditRecord` within the active UoW."""
        ...

    def get_run(self, *, tenant_id: str, audit_id: str) -> Optional[CalculationAuditRecord]:
        """Fetch an audit record strictly owned by `tenant_id`."""
        ...

    def list_runs_by_input_digest(
        self,
        *,
        tenant_id: str,
        digest: str,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[CalculationAuditRecord]:
        """List audit records owned by `tenant_id` matching an exact SHA-256 input digest."""
        ...


@runtime_checkable
class ChurnStateRepository(Protocol):
    """Repository protocol for tenant-isolated point-in-time churn-control lookups."""

    def get_latest_state(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        engine_name: str,
        as_of_date: Optional[date] = None,
    ) -> Optional[ChurnStateSnapshot]:
        """Return latest state for `tenant_id` with `evaluated_on <= as_of_date`."""
        ...

    def save_state(self, snapshot: ChurnStateSnapshot) -> None:
        """Persist a new point-in-time churn snapshot for `snapshot.tenant_id`."""
        ...


@runtime_checkable
class InputSnapshotRepository(Protocol):
    """Repository protocol for immutable tenant-isolated filing/input snapshots."""

    def save_snapshot(self, snapshot: InputSnapshotRecord) -> None:
        """Persist an immutable versioned snapshot within the active UoW."""
        ...

    def resolve_point_in_time(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        source_domain: str,
        period_end: date,
        statement_basis: str,
        as_of_date: date,
    ) -> Optional[InputSnapshotRecord]:
        """Resolve latest restatement owned by `tenant_id` with `available_as_of <= as_of_date`."""
        ...


@runtime_checkable
class PortfolioSnapshotRepository(Protocol):
    """Repository protocol for chronological tenant-isolated portfolio snapshots."""

    def save_portfolio_snapshot(self, snapshot: PortfolioSnapshotRecord) -> None:
        """Persist a portfolio valuation/target snapshot."""
        ...

    def list_portfolio_snapshots(
        self,
        *,
        tenant_id: str,
        portfolio_id: str,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[PortfolioSnapshotRecord]:
        """Return chronological portfolio snapshots strictly for `(tenant_id, portfolio_id)`."""
        ...


@runtime_checkable
class UnitOfWork(Protocol):
    """Storage-agnostic transactional Unit-of-Work seam."""

    audit_ledger: AuditLedgerRepository
    churn_states: ChurnStateRepository
    input_snapshots: InputSnapshotRepository
    portfolio_snapshots: PortfolioSnapshotRepository

    def __enter__(self) -> "UnitOfWork":
        ...

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        ...

    def commit(self) -> None:
        ...

    def rollback(self) -> None:
        ...


class InMemoryAuditLedgerRepository:
    """Tenant-isolated in-memory audit ledger (for unit tests / dry-runs only)."""

    def __init__(self, store: Optional[list[CalculationAuditRecord]] = None) -> None:
        self._store: list[CalculationAuditRecord] = store if store is not None else []
        self._staged: list[CalculationAuditRecord] = []

    def record_run(self, record: CalculationAuditRecord) -> CalculationAuditRecord:
        if record.idempotency_key is not None:
            for existing in self._store + self._staged:
                if (
                    existing.tenant_id == record.tenant_id
                    and existing.engine_name == record.engine_name
                    and existing.idempotency_key == record.idempotency_key
                ):
                    if existing.input_digest_sha256 != record.input_digest_sha256:
                        raise IdempotencyConflictError(
                            f"Idempotency key {record.idempotency_key!r} reused with mismatched input digest."
                        )
                    return existing
        if any(existing.audit_id == record.audit_id for existing in self._store + self._staged):
            raise PersistenceValidationError("Audit record audit_id violated uniqueness constraint.")
        self._staged.append(record)
        return record

    def get_run(self, *, tenant_id: str, audit_id: str) -> Optional[CalculationAuditRecord]:
        tid = require_non_empty_tenant_id(tenant_id)
        for item in reversed(self._staged):
            if item.tenant_id == tid and item.audit_id == audit_id:
                return item
        for item in reversed(self._store):
            if item.tenant_id == tid and item.audit_id == audit_id:
                return item
        return None

    def list_runs_by_input_digest(
        self,
        *,
        tenant_id: str,
        digest: str,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[CalculationAuditRecord]:
        tid = require_non_empty_tenant_id(tenant_id)
        checked_limit, checked_offset = validate_pagination_bounds(limit, offset)
        matches = sorted(
            [
                r
                for r in (self._store + self._staged)
                if r.tenant_id == tid and r.input_digest_sha256 == digest
            ],
            key=lambda r: (r.recorded_at_utc, r.audit_id),
        )
        if checked_offset:
            matches = matches[checked_offset:]
        if checked_limit is not None:
            matches = matches[:checked_limit]
        return matches

    def _commit(self) -> None:
        self._store.extend(self._staged)
        self._staged.clear()

    def _rollback(self) -> None:
        self._staged.clear()


class InMemoryChurnStateRepository:
    """Tenant-isolated in-memory churn store enforcing `evaluated_on <= as_of_date`."""

    def __init__(self, store: Optional[list[ChurnStateSnapshot]] = None) -> None:
        self._store: list[ChurnStateSnapshot] = store if store is not None else []
        self._staged: list[ChurnStateSnapshot] = []

    @staticmethod
    def _natural_key(snapshot: ChurnStateSnapshot) -> tuple[str, str, str, date]:
        return (
            snapshot.tenant_id,
            snapshot.entity_id,
            snapshot.engine_name,
            snapshot.evaluated_on,
        )

    def get_latest_state(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        engine_name: str,
        as_of_date: Optional[date] = None,
    ) -> Optional[ChurnStateSnapshot]:
        tid = require_non_empty_tenant_id(tenant_id)
        merged: dict[tuple[str, str, str, date], ChurnStateSnapshot] = {}
        for item in self._store:
            merged[self._natural_key(item)] = item
        for item in self._staged:
            merged[self._natural_key(item)] = item

        eligible = [
            s
            for s in merged.values()
            if s.tenant_id == tid
            and s.entity_id == entity_id
            and s.engine_name == engine_name
            and (as_of_date is None or s.evaluated_on <= as_of_date)
        ]
        if not eligible:
            return None
        return max(eligible, key=lambda s: s.evaluated_on)

    def save_state(self, snapshot: ChurnStateSnapshot) -> None:
        key = self._natural_key(snapshot)
        self._staged = [s for s in self._staged if self._natural_key(s) != key]
        self._staged.append(snapshot)

    def _commit(self) -> None:
        staged_by_key = {self._natural_key(s): s for s in self._staged}
        self._store[:] = [
            s for s in self._store if self._natural_key(s) not in staged_by_key
        ]
        self._store.extend(staged_by_key.values())
        self._staged.clear()

    def _rollback(self) -> None:
        self._staged.clear()


class InMemoryInputSnapshotRepository:
    """Tenant-isolated in-memory input snapshot repository."""

    def __init__(self, store: Optional[list[InputSnapshotRecord]] = None) -> None:
        self._store: list[InputSnapshotRecord] = store if store is not None else []
        self._staged: list[InputSnapshotRecord] = []

    def save_snapshot(self, snapshot: InputSnapshotRecord) -> None:
        key = (
            snapshot.tenant_id,
            snapshot.entity_id,
            snapshot.source_domain,
            snapshot.period_end,
            snapshot.statement_basis,
            snapshot.restatement_sequence,
        )
        for existing in self._store + self._staged:
            if existing.snapshot_id == snapshot.snapshot_id:
                raise PersistenceValidationError("Duplicate input snapshot snapshot_id.")
            ex_key = (
                existing.tenant_id,
                existing.entity_id,
                existing.source_domain,
                existing.period_end,
                existing.statement_basis,
                existing.restatement_sequence,
            )
            if ex_key == key:
                raise PersistenceValidationError("Duplicate input snapshot restatement key.")
        self._staged.append(snapshot)

    def resolve_point_in_time(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        source_domain: str,
        period_end: date,
        statement_basis: str,
        as_of_date: date,
    ) -> Optional[InputSnapshotRecord]:
        tid = require_non_empty_tenant_id(tenant_id)
        eligible = [
            s
            for s in (self._store + self._staged)
            if s.tenant_id == tid
            and s.entity_id == entity_id
            and s.source_domain == source_domain
            and s.period_end == period_end
            and s.statement_basis == statement_basis
            and s.available_as_of <= as_of_date
        ]
        if not eligible:
            return None
        return max(eligible, key=lambda s: (s.available_as_of, s.restatement_sequence))

    def _commit(self) -> None:
        self._store.extend(self._staged)
        self._staged.clear()

    def _rollback(self) -> None:
        self._staged.clear()


class InMemoryPortfolioSnapshotRepository:
    """Tenant-isolated in-memory chronological portfolio snapshots."""

    def __init__(self, store: Optional[list[PortfolioSnapshotRecord]] = None) -> None:
        self._store: list[PortfolioSnapshotRecord] = store if store is not None else []
        self._staged: list[PortfolioSnapshotRecord] = []

    def save_portfolio_snapshot(self, snapshot: PortfolioSnapshotRecord) -> None:
        if any(
            existing.portfolio_snapshot_id == snapshot.portfolio_snapshot_id
            for existing in self._store + self._staged
        ):
            raise PersistenceValidationError(
                "Portfolio snapshot portfolio_snapshot_id violated uniqueness constraint."
            )
        self._staged.append(snapshot)

    def list_portfolio_snapshots(
        self,
        *,
        tenant_id: str,
        portfolio_id: str,
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> list[PortfolioSnapshotRecord]:
        tid = require_non_empty_tenant_id(tenant_id)
        checked_limit, checked_offset = validate_pagination_bounds(limit, offset)
        matches = sorted(
            [
                s
                for s in (self._store + self._staged)
                if s.tenant_id == tid and s.portfolio_id == portfolio_id
            ],
            key=lambda s: (s.snapshot_date, s.portfolio_snapshot_id),
        )
        if checked_offset:
            matches = matches[checked_offset:]
        if checked_limit is not None:
            matches = matches[:checked_limit]
        return matches

    def _commit(self) -> None:
        self._store.extend(self._staged)
        self._staged.clear()

    def _rollback(self) -> None:
        self._staged.clear()


class InMemoryUnitOfWork:
    """Atomic in-memory Unit-of-Work mirroring SQL transaction commit/rollback behavior."""

    def __init__(
        self,
        audit_store: Optional[list[CalculationAuditRecord]] = None,
        churn_store: Optional[list[ChurnStateSnapshot]] = None,
        input_store: Optional[list[InputSnapshotRecord]] = None,
        portfolio_store: Optional[list[PortfolioSnapshotRecord]] = None,
    ) -> None:
        self._audit_store = audit_store if audit_store is not None else []
        self._churn_store = churn_store if churn_store is not None else []
        self._input_store = input_store if input_store is not None else []
        self._portfolio_store = portfolio_store if portfolio_store is not None else []
        self.audit_ledger = InMemoryAuditLedgerRepository(self._audit_store)
        self.churn_states = InMemoryChurnStateRepository(self._churn_store)
        self.input_snapshots = InMemoryInputSnapshotRepository(self._input_store)
        self.portfolio_snapshots = InMemoryPortfolioSnapshotRepository(self._portfolio_store)
        self.committed = False

    def __enter__(self) -> "InMemoryUnitOfWork":
        self.committed = False
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None or not self.committed:
            self.rollback()

    def commit(self) -> None:
        self.audit_ledger._commit()
        self.churn_states._commit()
        self.input_snapshots._commit()
        self.portfolio_snapshots._commit()
        self.committed = True

    def rollback(self) -> None:
        self.audit_ledger._rollback()
        self.churn_states._rollback()
        self.input_snapshots._rollback()
        self.portfolio_snapshots._rollback()
        self.committed = False
