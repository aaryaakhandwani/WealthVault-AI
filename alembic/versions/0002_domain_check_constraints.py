"""Add domain-level CHECK constraints for point-in-time ordering and non-negative values.

Revision ID: 0002_domain_check_constraints
Revises: 0001_initial_tenant_persistence
Create Date: 2026-12-05
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0002_domain_check_constraints"
down_revision: Union[str, Sequence[str], None] = "0001_initial_tenant_persistence"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("input_snapshots", schema=None) as batch_op:
        batch_op.create_check_constraint(
            "ck_input_snapshots_pit_order",
            "available_as_of >= period_end",
        )
        batch_op.create_check_constraint(
            "ck_input_snapshots_restatement_nonneg",
            "restatement_sequence >= 0",
        )

    with op.batch_alter_table("portfolio_snapshots", schema=None) as batch_op:
        batch_op.create_check_constraint(
            "ck_portfolio_snapshots_total_nonneg",
            "total_value_inr >= 0.0",
        )


def downgrade() -> None:
    with op.batch_alter_table("portfolio_snapshots", schema=None) as batch_op:
        batch_op.drop_constraint("ck_portfolio_snapshots_total_nonneg", type_="check")

    with op.batch_alter_table("input_snapshots", schema=None) as batch_op:
        batch_op.drop_constraint("ck_input_snapshots_restatement_nonneg", type_="check")
        batch_op.drop_constraint("ck_input_snapshots_pit_order", type_="check")
