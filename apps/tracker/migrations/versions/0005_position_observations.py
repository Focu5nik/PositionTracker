"""Persist position observations and completed checks.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_job_status", "check_jobs", type_="check")
    op.create_check_constraint("ck_job_status", "check_jobs", "status IN ('PENDING', 'SUCCEEDED')")
    op.create_table(
        "position_observations",
        sa.Column("check_id", sa.Uuid(), sa.ForeignKey("check_jobs.id"), primary_key=True),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False),
        sa.Column("result_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source_method", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "(outcome = 'FOUND' AND rank IS NOT NULL AND rank >= 1) OR "
            "(outcome IN ('NOT_FOUND', 'NO_DATA', 'AMBIGUOUS') AND rank IS NULL)",
            name="ck_position_observation_outcome_rank",
        ),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE check_jobs, position_observations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM position_observations)
                OR EXISTS (SELECT 1 FROM check_jobs WHERE status = 'SUCCEEDED') THEN
                RAISE EXCEPTION 'Tracker v0.8 downgrade requires no observations or succeeded checks.';
            END IF;
        END $$;
    """)
    op.drop_table("position_observations")
    op.drop_constraint("ck_job_status", "check_jobs", type_="check")
    op.create_check_constraint("ck_job_status", "check_jobs", "status = 'PENDING'")
