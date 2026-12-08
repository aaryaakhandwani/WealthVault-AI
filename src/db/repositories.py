"""SQLAlchemy 2.x tenant-isolated repository adapters and UnitOfWork."""

from __future__ import annotations

from datetime import date, timezone
from typing import Any, Optional

from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from src.core.persistence import (
    AuditRunStatus,
    CalculationAuditRecord,
    ChurnStateSnapshot,
    IdempotencyConflictError,
    InputSnapshotRecord,
    PersistenceValidationError,
    PortfolioSnapshotRecord,
    require_non_empty_tenant_id,
    validate_pagination_bounds,
)
from src.db.models import (
    CalculationAuditRunORM,
    ChurnStateORM,
    InputSnapshotORM,
    PortfolioSnapshotORM,
)


def _to_audit_record(row: CalculationAuditRunORM) -> CalculationAuditRecord:
    rec_dt = row.recorded_at_utc
    if rec_dt.tzinfo is None:
        rec_dt = rec_dt.replace(tzinfo=timezone.utc)
    return CalculationAuditRecord(
        audit_id=row.audit_id,
        tenant_id=row.tenant_id,
        subject_id=row.subject_id,
        request_id=row.request_id,
        idempotency_key=row.idempotency_key,
        engine_name=row.engine_name,
        engine_version=row.engine_version,
        config_version=row.config_version,
        input_digest_sha256=row.input_digest_sha256,
        as_of_date=row.as_of_date,
        status=AuditRunStatus(row.status),
        outputs_json=dict(row.outputs_json or {}),
        recorded_at_utc=rec_dt,
    )


class SqlAlchemyAuditLedgerRepository:
    """Tenant-isolated SQLAlchemy implementation of `AuditLedgerRepository`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def record_run(self, record: CalculationAuditRecord) -> CalculationAuditRecord:
        if record.idempotency_key is not None:
            existing = self._session.execute(
                select(CalculationAuditRunORM).where(
                    CalculationAuditRunORM.tenant_id == record.tenant_id,
                    CalculationAuditRunORM.engine_name == record.engine_name,
                    CalculationAuditRunORM.idempotency_key == record.idempotency_key,
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing.input_digest_sha256 != record.input_digest_sha256:
                    raise IdempotencyConflictError(
                        f"Idempotency key {record.idempotency_key!r} reused with mismatched input digest."
                    )
                return _to_audit_record(existing)

        row = CalculationAuditRunORM(
            audit_id=record.audit_id,
            tenant_id=record.tenant_id,
            subject_id=record.subject_id,
            request_id=record.request_id,
            idempotency_key=record.idempotency_key,
            engine_name=record.engine_name,
            engine_version=record.engine_version,
            config_version=record.config_version,
            input_digest_sha256=record.input_digest_sha256,
            as_of_date=record.as_of_date,
            status=record.status.value,
            outputs_json=dict(record.outputs_json),
            recorded_at_utc=record.recorded_at_utc,
        )
        try:
            with self._session.begin_nested():
                self._session.add(row)
                self._session.flush()
            return record
        except IntegrityError as exc:
            if record.idempotency_key is not None:
                existing = self._session.execute(
                    select(CalculationAuditRunORM).where(
                        CalculationAuditRunORM.tenant_id == record.tenant_id,
                        CalculationAuditRunORM.engine_name == record.engine_name,
                        CalculationAuditRunORM.idempotency_key == record.idempotency_key,
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    if existing.input_digest_sha256 != record.input_digest_sha256:
                        raise IdempotencyConflictError(
                            f"Idempotency key {record.idempotency_key!r} reused with mismatched input digest."
                        ) from exc
                    return _to_audit_record(existing)
            raise PersistenceValidationError(
                "Audit record insertion violated uniqueness constraint."
            ) from exc

    def get_run(self, *, tenant_id: str, audit_id: str) -> Optional[CalculationAuditRecord]:
        tid = require_non_empty_tenant_id(tenant_id)
        row = self._session.execute(
            select(CalculationAuditRunORM).where(
                CalculationAuditRunORM.tenant_id == tid,
                CalculationAuditRunORM.audit_id == audit_id,
            )
        ).scalar_one_or_none()
        return _to_audit_record(row) if row is not None else None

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
        stmt = (
            select(CalculationAuditRunORM)
            .where(
                CalculationAuditRunORM.tenant_id == tid,
                CalculationAuditRunORM.input_digest_sha256 == digest,
            )
            .order_by(CalculationAuditRunORM.recorded_at_utc, CalculationAuditRunORM.audit_id)
            .offset(checked_offset)
        )
        if checked_limit is not None:
            stmt = stmt.limit(checked_limit)
        rows = self._session.execute(stmt).scalars().all()
        return [_to_audit_record(r) for r in rows]


class SqlAlchemyChurnStateRepository:
    """Tenant-isolated SQLAlchemy implementation of `ChurnStateRepository`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_latest_state(
        self,
        *,
        tenant_id: str,
        entity_id: str,
        engine_name: str,
        as_of_date: Optional[date] = None,
    ) -> Optional[ChurnStateSnapshot]:
        tid = require_non_empty_tenant_id(tenant_id)
        stmt = select(ChurnStateORM).where(
            ChurnStateORM.tenant_id == tid,
            ChurnStateORM.entity_id == entity_id,
            ChurnStateORM.engine_name == engine_name,
        )
        if as_of_date is not None:
            stmt = stmt.where(ChurnStateORM.evaluated_on <= as_of_date)
        row = self._session.execute(
            stmt.order_by(desc(ChurnStateORM.evaluated_on)).limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        return ChurnStateSnapshot(
            tenant_id=row.tenant_id,
            entity_id=row.entity_id,
            engine_name=row.engine_name,
            decision_score=row.decision_score,
            recommendation=row.recommendation,
            evaluated_on=row.evaluated_on,
            last_sell_on=row.last_sell_on,
            subject_id=row.subject_id,
            audit_id=row.audit_id,
        )

    def save_state(self, snapshot: ChurnStateSnapshot) -> None:
        existing = self._session.execute(
            select(ChurnStateORM).where(
                ChurnStateORM.tenant_id == snapshot.tenant_id,
                ChurnStateORM.entity_id == snapshot.entity_id,
                ChurnStateORM.engine_name == snapshot.engine_name,
                ChurnStateORM.evaluated_on == snapshot.evaluated_on,
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.decision_score = snapshot.decision_score
            existing.recommendation = snapshot.recommendation
            existing.last_sell_on = snapshot.last_sell_on
            existing.subject_id = snapshot.subject_id
            existing.audit_id = snapshot.audit_id
            self._session.flush()
            return

        row = ChurnStateORM(
            tenant_id=snapshot.tenant_id,
            entity_id=snapshot.entity_id,
            engine_name=snapshot.engine_name,
            decision_score=snapshot.decision_score,
            recommendation=snapshot.recommendation,
            evaluated_on=snapshot.evaluated_on,
            last_sell_on=snapshot.last_sell_on,
            subject_id=snapshot.subject_id,
            audit_id=snapshot.audit_id,
        )
        try:
            with self._session.begin_nested():
                self._session.add(row)
                self._session.flush()
        except IntegrityError as exc:
            existing = self._session.execute(
                select(ChurnStateORM).where(
                    ChurnStateORM.tenant_id == snapshot.tenant_id,
                    ChurnStateORM.entity_id == snapshot.entity_id,
                    ChurnStateORM.engine_name == snapshot.engine_name,
                    ChurnStateORM.evaluated_on == snapshot.evaluated_on,
                )
            ).scalar_one_or_none()
            if existing is None:
                raise PersistenceValidationError(
                    "Concurrent churn state update conflicted and row disappeared."
                ) from exc
            existing.decision_score = snapshot.decision_score
            existing.recommendation = snapshot.recommendation
            existing.last_sell_on = snapshot.last_sell_on
            existing.subject_id = snapshot.subject_id
            existing.audit_id = snapshot.audit_id
            self._session.flush()


class SqlAlchemyInputSnapshotRepository:
    """Tenant-isolated SQLAlchemy implementation of `InputSnapshotRepository`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def save_snapshot(self, snapshot: InputSnapshotRecord) -> None:
        row = InputSnapshotORM(
            snapshot_id=snapshot.snapshot_id,
            tenant_id=snapshot.tenant_id,
            entity_id=snapshot.entity_id,
            source_domain=snapshot.source_domain,
            period_end=snapshot.period_end,
            available_as_of=snapshot.available_as_of,
            statement_basis=snapshot.statement_basis,
            restatement_sequence=snapshot.restatement_sequence,
            payload_digest_sha256=snapshot.payload_digest_sha256,
            normalized_payload_json=dict(snapshot.normalized_payload_json),
            created_at_utc=snapshot.created_at_utc,
        )
        try:
            with self._session.begin_nested():
                self._session.add(row)
                self._session.flush()
        except IntegrityError as exc:
            raise PersistenceValidationError(
                "Duplicate immutable input snapshot version key."
            ) from exc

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
        row = self._session.execute(
            select(InputSnapshotORM)
            .where(
                InputSnapshotORM.tenant_id == tid,
                InputSnapshotORM.entity_id == entity_id,
                InputSnapshotORM.source_domain == source_domain,
                InputSnapshotORM.period_end == period_end,
                InputSnapshotORM.statement_basis == statement_basis,
                InputSnapshotORM.available_as_of <= as_of_date,
            )
            .order_by(
                desc(InputSnapshotORM.available_as_of),
                desc(InputSnapshotORM.restatement_sequence),
            )
            .limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        created = row.created_at_utc
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return InputSnapshotRecord(
            snapshot_id=row.snapshot_id,
            tenant_id=row.tenant_id,
            entity_id=row.entity_id,
            source_domain=row.source_domain,
            period_end=row.period_end,
            available_as_of=row.available_as_of,
            statement_basis=row.statement_basis,
            restatement_sequence=row.restatement_sequence,
            payload_digest_sha256=row.payload_digest_sha256,
            normalized_payload_json=dict(row.normalized_payload_json or {}),
            created_at_utc=created,
        )


class SqlAlchemyPortfolioSnapshotRepository:
    """Tenant-isolated SQLAlchemy implementation of `PortfolioSnapshotRepository`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def save_portfolio_snapshot(self, snapshot: PortfolioSnapshotRecord) -> None:
        row = PortfolioSnapshotORM(
            portfolio_snapshot_id=snapshot.portfolio_snapshot_id,
            tenant_id=snapshot.tenant_id,
            portfolio_id=snapshot.portfolio_id,
            snapshot_date=snapshot.snapshot_date,
            total_value_inr=snapshot.total_value_inr,
            net_external_flow_inr=snapshot.net_external_flow_inr,
            target_weights_json=dict(snapshot.target_weights_json),
            turnover=snapshot.turnover,
            audit_id=snapshot.audit_id,
        )
        try:
            with self._session.begin_nested():
                self._session.add(row)
                self._session.flush()
        except IntegrityError as exc:
            raise PersistenceValidationError(
                "Portfolio snapshot violated persistence uniqueness or value constraint."
            ) from exc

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
        stmt = (
            select(PortfolioSnapshotORM)
            .where(
                PortfolioSnapshotORM.tenant_id == tid,
                PortfolioSnapshotORM.portfolio_id == portfolio_id,
            )
            .order_by(PortfolioSnapshotORM.snapshot_date, PortfolioSnapshotORM.portfolio_snapshot_id)
            .offset(checked_offset)
        )
        if checked_limit is not None:
            stmt = stmt.limit(checked_limit)
        rows = self._session.execute(stmt).scalars().all()
        return [
            PortfolioSnapshotRecord(
                portfolio_snapshot_id=r.portfolio_snapshot_id,
                tenant_id=r.tenant_id,
                portfolio_id=r.portfolio_id,
                snapshot_date=r.snapshot_date,
                total_value_inr=r.total_value_inr,
                net_external_flow_inr=r.net_external_flow_inr,
                target_weights_json=dict(r.target_weights_json or {}),
                turnover=r.turnover,
                audit_id=r.audit_id,
            )
            for r in rows
        ]


class SqlAlchemyUnitOfWork:
    """Transactional SQLAlchemy Unit-of-Work managing one database session lifecycle."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory
        self._session: Optional[Session] = None
        self.audit_ledger: SqlAlchemyAuditLedgerRepository
        self.churn_states: SqlAlchemyChurnStateRepository
        self.input_snapshots: SqlAlchemyInputSnapshotRepository
        self.portfolio_snapshots: SqlAlchemyPortfolioSnapshotRepository
        self.committed = False

    def __enter__(self) -> "SqlAlchemyUnitOfWork":
        self._session = self._session_factory()
        self._session.begin()
        self.audit_ledger = SqlAlchemyAuditLedgerRepository(self._session)
        self.churn_states = SqlAlchemyChurnStateRepository(self._session)
        self.input_snapshots = SqlAlchemyInputSnapshotRepository(self._session)
        self.portfolio_snapshots = SqlAlchemyPortfolioSnapshotRepository(self._session)
        self.committed = False
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._session is None:
            return
        try:
            if exc_type is not None or not self.committed:
                self._session.rollback()
        finally:
            self._session.close()
            self._session = None

    def commit(self) -> None:
        if self._session is None:
            raise PersistenceValidationError("UnitOfWork session is not active.")
        self._session.commit()
        self.committed = True

    def rollback(self) -> None:
        if self._session is not None:
            self._session.rollback()
        self.committed = False
