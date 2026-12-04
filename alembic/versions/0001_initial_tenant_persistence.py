"""Initial tenant-isolated audit, snapshot, churn, and portfolio persistence tables.

Revision ID: 0001_initial_tenant_persistence
Revises:
Create Date: 2026-12-05
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_tenant_persistence"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "input_snapshots",
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("source_domain", sa.String(length=64), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("available_as_of", sa.Date(), nullable=False),
        sa.Column("statement_basis", sa.String(length=32), nullable=False),
        sa.Column("restatement_sequence", sa.Integer(), nullable=False),
        sa.Column("payload_digest_sha256", sa.String(length=64), nullable=False),
        sa.Column("normalized_payload_json", _JSON_TYPE, nullable=False),
        sa.Column("created_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("snapshot_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "entity_id",
            "source_domain",
            "period_end",
            "statement_basis",
            "restatement_sequence",
            name="uq_input_snapshots_pit_version",
        ),
    )
    op.create_index("ix_input_snapshots_tenant_id", "input_snapshots", ["tenant_id"])
    op.create_index(
        "ix_input_snapshots_tenant_entity_avail",
        "input_snapshots",
        ["tenant_id", "entity_id", "available_as_of"],
    )

    op.create_table(
        "calculation_audit_runs",
        sa.Column("audit_id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("subject_id", sa.String(length=128), nullable=True),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("engine_name", sa.String(length=64), nullable=False),
        sa.Column("engine_version", sa.String(length=64), nullable=False),
        sa.Column("config_version", sa.String(length=64), nullable=False),
        sa.Column("input_digest_sha256", sa.String(length=64), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("outputs_json", _JSON_TYPE, nullable=False),
        sa.Column("recorded_at_utc", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("audit_id"),
        sa.UniqueConstraint(
            "tenant_id",
            "engine_name",
            "idempotency_key",
            name="uq_audit_runs_tenant_engine_idemp",
        ),
    )
    op.create_index("ix_calculation_audit_runs_tenant_id", "calculation_audit_runs", ["tenant_id"])
    op.create_index(
        "ix_audit_runs_tenant_digest",
        "calculation_audit_runs",
        ["tenant_id", "input_digest_sha256"],
    )

    op.create_table(
        "churn_state_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("engine_name", sa.String(length=64), nullable=False),
        sa.Column("decision_score", sa.Float(), nullable=False),
        sa.Column("recommendation", sa.String(length=32), nullable=False),
        sa.Column("evaluated_on", sa.Date(), nullable=False),
        sa.Column("last_sell_on", sa.Date(), nullable=True),
        sa.Column("subject_id", sa.String(length=128), nullable=True),
        sa.Column("audit_id", sa.String(length=36), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "entity_id",
            "engine_name",
            "evaluated_on",
            name="uq_churn_state_tenant_entity_engine_date",
        ),
    )
    op.create_index("ix_churn_state_history_tenant_id", "churn_state_history", ["tenant_id"])
    op.create_index(
        "ix_churn_state_lookup",
        "churn_state_history",
        ["tenant_id", "entity_id", "engine_name", "evaluated_on"],
    )

    op.create_table(
        "portfolio_snapshots",
        sa.Column("portfolio_snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("portfolio_id", sa.String(length=64), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("total_value_inr", sa.Float(), nullable=False),
        sa.Column("net_external_flow_inr", sa.Float(), nullable=True),
        sa.Column("target_weights_json", _JSON_TYPE, nullable=False),
        sa.Column("turnover", sa.Float(), nullable=True),
        sa.Column("audit_id", sa.String(length=36), nullable=True),
        sa.PrimaryKeyConstraint("portfolio_snapshot_id"),
    )
    op.create_index("ix_portfolio_snapshots_tenant_id", "portfolio_snapshots", ["tenant_id"])
    op.create_index(
        "ix_portfolio_snapshots_tenant_port_date",
        "portfolio_snapshots",
        ["tenant_id", "portfolio_id", "snapshot_date"],
    )


def downgrade() -> None:
    op.drop_index("ix_portfolio_snapshots_tenant_port_date", table_name="portfolio_snapshots")
    op.drop_index("ix_portfolio_snapshots_tenant_id", table_name="portfolio_snapshots")
    op.drop_table("portfolio_snapshots")

    op.drop_index("ix_churn_state_lookup", table_name="churn_state_history")
    op.drop_index("ix_churn_state_history_tenant_id", table_name="churn_state_history")
    op.drop_table("churn_state_history")

    op.drop_index("ix_audit_runs_tenant_digest", table_name="calculation_audit_runs")
    op.drop_index("ix_calculation_audit_runs_tenant_id", table_name="calculation_audit_runs")
    op.drop_table("calculation_audit_runs")

    op.drop_index("ix_input_snapshots_tenant_entity_avail", table_name="input_snapshots")
    op.drop_index("ix_input_snapshots_tenant_id", table_name="input_snapshots")
    op.drop_table("input_snapshots")
