"""Index runs in project history order.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_run_project_history",
        "tracking_runs",
        ["project_id", sa.text("accepted_at DESC"), sa.text("id DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_run_project_history", table_name="tracking_runs")
