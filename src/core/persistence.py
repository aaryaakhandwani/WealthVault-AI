"""Provider-neutral persistence, audit digest, churn-state, and Unit-of-Work contracts.

Defines storage-agnostic protocols and canonical SHA-256 payload hashing aligned with:
- `FINANCE ENGINE V1` Sections 15 & 20.1-20.2 (provenance, restatement & PIT traceability)
- `wealth_vault_app_modified).pdf` Section 8.1 Step 11 (Audit Trail)
- Equity (§7.2), Mutual Fund (§16.5), and Smart Liquidation (§18) churn-control lookups

No database driver, SQL dialect, tenant schema, or ORM lock-in is introduced here.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any, Optional, Protocol, runtime_checkable
from uuid import uuid4

from pydantic import BaseModel


class AuditRunStatus(str, Enum):
    """Lifecycle outcome of a quantitative engine calculation run."""

    SUCCEEDED = "SUCCEEDED"
    REJECTED = "REJECTED"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    PARTIAL = "PARTIAL"


def _canonicalize_for_json(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return _canonicalize_for_json(value.model_dump(mode="json"))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _canonicalize_for_json(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canonicalize_for_json(v) for v in value]
    return value


def compute_canonical_payload_digest(payload: Any) -> str:
    """Compute a deterministic lowercase SHA-256 hex digest for canonical payloads."""
    normalized = _canonicalize_for_json(payload)
    encoded = json.dumps(
        normalized,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class CalculationAuditRecord:
    """Immutable calculation-run provenance record (`Step 11 Audit Trail`)."""

    engine_name: str
    engine_version: str
    config_version: str
    input_digest_sha256: str
    as_of_date: date
    status: AuditRunStatus
    request_id: Optional[str] = None
    subject_id: Optional[str] = None
    tenant_id: Optional[str] = None
    audit_id: str = field(default_factory=lambda: str(uuid4()))
    recorded_at_utc: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class ChurnStateSnapshot:
    """Point-in-time recommendation & score snapshot for cross-engine churn control."""

    entity_id: str
    engine_name: str
    decision_score: float
    recommendation: str
    evaluated_on: date
    last_sell_on: Optional[date] = None
    subject_id: Optional[str] = None
    tenant_id: Optional[str] = None


@runtime_checkable
class AuditLedgerRepository(Protocol):
    """Repository protocol for append-only calculation audit ledgers."""

    def record_run(self, record: CalculationAuditRecord) -> None:
        """Append a `CalculationAuditRecord` within the active unit of work."""
        ...

    def get_run(self, audit_id: str) -> Optional[CalculationAuditRecord]:
        """Fetch an audit record by `audit_id` if present."""
        ...

    def list_runs_by_input_digest(self, digest: str) -> list[CalculationAuditRecord]:
        """List audit records matching an exact SHA-256 canonical input digest."""
        ...


@runtime_checkable
class ChurnStateRepository(Protocol):
    """Repository protocol for point-in-time churn-control prior state retrieval."""

    def get_latest_state(
        self,
        entity_id: str,
        engine_name: str,
        *,
        as_of_date: Optional[date] = None,
    ) -> Optional[ChurnStateSnapshot]:
        """Return latest state with `evaluated_on <= as_of_date` (no lookahead)."""
        ...

    def save_state(self, snapshot: ChurnStateSnapshot) -> None:
        """Persist a new point-in-time churn snapshot."""
        ...


@runtime_checkable
class UnitOfWork(Protocol):
    """Storage-agnostic transactional Unit-of-Work seam."""

    audit_ledger: AuditLedgerRepository
    churn_states: ChurnStateRepository

    def __enter__(self) -> "UnitOfWork":
        ...

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        ...

    def commit(self) -> None:
        ...

    def rollback(self) -> None:
        ...


class InMemoryAuditLedgerRepository:
    """Deterministic in-memory audit ledger (for unit tests / local dry-runs only)."""

    def __init__(self, store: Optional[list[CalculationAuditRecord]] = None) -> None:
        self._store: list[CalculationAuditRecord] = store if store is not None else []
        self._staged: list[CalculationAuditRecord] = []

    def record_run(self, record: CalculationAuditRecord) -> None:
        self._staged.append(record)

    def get_run(self, audit_id: str) -> Optional[CalculationAuditRecord]:
        for item in reversed(self._staged):
            if item.audit_id == audit_id:
                return item
        for item in reversed(self._store):
            if item.audit_id == audit_id:
                return item
        return None

    def list_runs_by_input_digest(self, digest: str) -> list[CalculationAuditRecord]:
        combined = self._store + self._staged
        return [r for r in combined if r.input_digest_sha256 == digest]

    def _commit(self) -> None:
        self._store.extend(self._staged)
        self._staged.clear()

    def _rollback(self) -> None:
        self._staged.clear()


class InMemoryChurnStateRepository:
    """Deterministic in-memory churn-state store enforcing `evaluated_on <= as_of_date`."""

    def __init__(self, store: Optional[list[ChurnStateSnapshot]] = None) -> None:
        self._store: list[ChurnStateSnapshot] = store if store is not None else []
        self._staged: list[ChurnStateSnapshot] = []

    def get_latest_state(
        self,
        entity_id: str,
        engine_name: str,
        *,
        as_of_date: Optional[date] = None,
    ) -> Optional[ChurnStateSnapshot]:
        combined = self._store + self._staged
        eligible = [
            s
            for s in combined
            if s.entity_id == entity_id
            and s.engine_name == engine_name
            and (as_of_date is None or s.evaluated_on <= as_of_date)
        ]
        if not eligible:
            return None
        return max(eligible, key=lambda s: s.evaluated_on)

    def save_state(self, snapshot: ChurnStateSnapshot) -> None:
        self._staged.append(snapshot)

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
    ) -> None:
        self._audit_store = audit_store if audit_store is not None else []
        self._churn_store = churn_store if churn_store is not None else []
        self.audit_ledger = InMemoryAuditLedgerRepository(self._audit_store)
        self.churn_states = InMemoryChurnStateRepository(self._churn_store)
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
        self.committed = True

    def rollback(self) -> None:
        self.audit_ledger._rollback()
        self.churn_states._rollback()
        self.committed = False
