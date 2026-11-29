"""Add the dispatch reservation and worker claim to check jobs.

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("check_jobs", sa.Column("dispatch_token", sa.Uuid(), nullable=True))
    op.add_column(
        "check_jobs",
        sa.Column("dispatch_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("check_jobs", sa.Column("lease_token", sa.Uuid(), nullable=True))
    op.drop_constraint("ck_job_status", "check_jobs", type_="check")
    op.create_check_constraint(
        "ck_job_status",
        "check_jobs",
        "status IN ('PENDING', 'DISPATCHING', 'QUEUED', 'RUNNING', 'SUCCEEDED')",
    )
    op.create_check_constraint(
        "ck_job_dispatch_claim",
        "check_jobs",
        "(status = 'DISPATCHING' AND dispatch_token IS NOT NULL AND dispatch_until IS NOT NULL) OR "
        "(status <> 'DISPATCHING' AND dispatch_token IS NULL AND dispatch_until IS NULL)",
    )
    op.create_check_constraint(
        "ck_job_execution_claim",
        "check_jobs",
        "(status = 'RUNNING') = (lease_token IS NOT NULL)",
    )
    op.create_index(
        "ix_job_pending_dispatch",
        "check_jobs",
        ["id"],
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_job_expiring_dispatch",
        "check_jobs",
        ["dispatch_until", "id"],
        postgresql_where=sa.text("status = 'DISPATCHING'"),
    )
    op.create_index(
        "ix_run_pending_planning",
        "tracking_runs",
        ["accepted_at", "id"],
        postgresql_where=sa.text("status = 'PENDING'"),
    )


def downgrade() -> None:
    op.drop_index("ix_run_pending_planning", table_name="tracking_runs")
    op.drop_index("ix_job_expiring_dispatch", table_name="check_jobs")
    op.drop_index("ix_job_pending_dispatch", table_name="check_jobs")
    op.drop_constraint("ck_job_execution_claim", "check_jobs", type_="check")
    op.drop_constraint("ck_job_dispatch_claim", "check_jobs", type_="check")
    op.execute(
        "UPDATE check_jobs SET status = 'PENDING' WHERE status IN ('DISPATCHING', 'QUEUED', 'RUNNING')"
    )
    op.drop_constraint("ck_job_status", "check_jobs", type_="check")
    op.create_check_constraint(
        "ck_job_status", "check_jobs", "status IN ('PENDING', 'SUCCEEDED')"
    )
    op.drop_column("check_jobs", "lease_token")
    op.drop_column("check_jobs", "dispatch_until")
    op.drop_column("check_jobs", "dispatch_token")
