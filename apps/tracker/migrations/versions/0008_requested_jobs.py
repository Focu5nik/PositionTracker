"""Move check publication to the requested jobs outbox.

Revision ID: 0008
Revises: 0007
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
    op.add_column(
        "check_jobs",
        sa.Column("attempt_no", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_check_constraint("ck_job_attempt_no", "check_jobs", "attempt_no > 0")

    op.create_table(
        "requested_jobs",
        sa.Column("check_id", sa.Uuid(), sa.ForeignKey("check_jobs.id"), primary_key=True),
        sa.Column("attempt_no", sa.Integer(), primary_key=True),
        sa.Column(
            "available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("attempt_no > 0", name="ck_requested_job_attempt_no"),
    )
    op.create_index(
        "ix_requested_job_unpublished",
        "requested_jobs",
        ["available_at", "check_id", "attempt_no"],
        postgresql_where=sa.text("published_at IS NULL"),
    )
    op.execute(
        "INSERT INTO requested_jobs (check_id, attempt_no) "
        "SELECT id, attempt_no FROM check_jobs WHERE status = 'PENDING'"
    )


def downgrade() -> None:
    op.drop_table("requested_jobs")
    op.drop_constraint("ck_job_attempt_no", "check_jobs", type_="check")
    op.drop_column("check_jobs", "attempt_no")
    op.add_column("check_jobs", sa.Column("dispatch_token", sa.Uuid(), nullable=True))
    op.add_column(
        "check_jobs", sa.Column("dispatch_until", sa.DateTime(timezone=True), nullable=True)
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
        "ck_job_execution_claim", "check_jobs", "(status = 'RUNNING') = (lease_token IS NOT NULL)"
    )
    op.create_index(
        "ix_job_pending_dispatch", "check_jobs", ["id"],
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_job_expiring_dispatch", "check_jobs", ["dispatch_until", "id"],
        postgresql_where=sa.text("status = 'DISPATCHING'"),
    )
