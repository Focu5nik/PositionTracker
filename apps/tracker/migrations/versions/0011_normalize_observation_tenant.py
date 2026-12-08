"""Resolve an observation's tenant through its run and project.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("position_observations", "tenant_id")


def downgrade() -> None:
    op.add_column(
        "position_observations", sa.Column("tenant_id", sa.BigInteger(), nullable=True)
    )
    op.execute("""
        UPDATE position_observations AS observation
        SET tenant_id = project.tenant_id
        FROM check_jobs AS job
        JOIN tracking_runs AS run ON run.id = job.run_id
        JOIN tracking_projects AS project ON project.id = run.project_id
        WHERE observation.check_id = job.id
    """)
    op.alter_column("position_observations", "tenant_id", nullable=False)
