"""Resolve an observation's run through its check job.

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("position_observations", "run_id")


def downgrade() -> None:
    op.add_column("position_observations", sa.Column("run_id", sa.Uuid(), nullable=True))
    op.execute("""
        UPDATE position_observations AS observation
        SET run_id = job.run_id
        FROM check_jobs AS job
        WHERE observation.check_id = job.id
    """)
    op.alter_column("position_observations", "run_id", nullable=False)
