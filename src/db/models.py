"""SQLAlchemy 2.x ORM models for WealthVault-AI tenant-isolated persistence."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

_JSON_PAYLOAD_TYPE = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    """Declarative base for all WealthVault-AI relational tables."""


class InputSnapshotORM(Base):
    """Immutable point-in-time filing/market input snapshot table."""

    __tablename__ = "input_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "entity_id",
            "source_domain",
            "period_end",
            "statement_basis",
            "restatement_sequence",
            name="uq_input_snapshots_pit_version",
        ),
        Index(
            "ix_input_snapshots_tenant_entity_avail",
            "tenant_id",
            "entity_id",
            "available_as_of",
        ),
        CheckConstraint(
            "available_as_of >= period_end",
            name="ck_input_snapshots_pit_order",
        ),
        CheckConstraint(
            "restatement_sequence >= 0",
            name="ck_input_snapshots_restatement_nonneg",
        ),
    )

    snapshot_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_domain: Mapped[str] = mapped_column(String(64), nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    available_as_of: Mapped[date] = mapped_column(Date, nullable=False)
    statement_basis: Mapped[str] = mapped_column(String(32), nullable=False)
    restatement_sequence: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    payload_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_payload_json: Mapped[dict[str, Any]] = mapped_column(
        _JSON_PAYLOAD_TYPE, nullable=False, default=dict
    )
    created_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class CalculationAuditRunORM(Base):
    """Append-only calculation audit ledger with tenant isolation & idempotency."""

    __tablename__ = "calculation_audit_runs"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "engine_name",
            "idempotency_key",
            name="uq_audit_runs_tenant_engine_idemp",
        ),
        Index(
            "ix_audit_runs_tenant_digest",
            "tenant_id",
            "input_digest_sha256",
        ),
    )

    audit_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    subject_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    request_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    engine_name: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_version: Mapped[str] = mapped_column(String(64), nullable=False)
    config_version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    as_of_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    outputs_json: Mapped[dict[str, Any]] = mapped_column(
        _JSON_PAYLOAD_TYPE, nullable=False, default=dict
    )
    recorded_at_utc: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class ChurnStateORM(Base):
    """Point-in-time recommendation & score history for churn control."""

    __tablename__ = "churn_state_history"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "entity_id",
            "engine_name",
            "evaluated_on",
            name="uq_churn_state_tenant_entity_engine_date",
        ),
        Index(
            "ix_churn_state_lookup",
            "tenant_id",
            "entity_id",
            "engine_name",
            "evaluated_on",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    engine_name: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_score: Mapped[float] = mapped_column(Float, nullable=False)
    recommendation: Mapped[str] = mapped_column(String(32), nullable=False)
    evaluated_on: Mapped[date] = mapped_column(Date, nullable=False)
    last_sell_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    subject_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    audit_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)


class PortfolioSnapshotORM(Base):
    """Chronological tenant-isolated portfolio valuation & target allocation snapshots."""

    __tablename__ = "portfolio_snapshots"
    __table_args__ = (
        Index(
            "ix_portfolio_snapshots_tenant_port_date",
            "tenant_id",
            "portfolio_id",
            "snapshot_date",
        ),
        CheckConstraint(
            "total_value_inr >= 0.0",
            name="ck_portfolio_snapshots_total_nonneg",
        ),
    )

    portfolio_snapshot_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    portfolio_id: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    total_value_inr: Mapped[float] = mapped_column(Float, nullable=False)
    net_external_flow_inr: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    target_weights_json: Mapped[dict[str, float]] = mapped_column(
        _JSON_PAYLOAD_TYPE, nullable=False, default=dict
    )
    turnover: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    audit_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
