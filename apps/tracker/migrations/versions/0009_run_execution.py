"""Add check retries, delivery generations and run deadlines.

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

from apps.tracker.src.tracker.projects.runs.policy import catalog_capacities

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

REQUEUE = """
    INSERT INTO requested_jobs (check_id, attempt_no)
    SELECT id, attempt_no FROM check_jobs WHERE status = 'PENDING'
    ON CONFLICT (check_id, attempt_no) DO UPDATE SET published_at = NULL
"""


def upgrade() -> None:
    op.add_column("tracking_runs", sa.Column("deadline_at", sa.DateTime(timezone=True)))
    op.add_column("tracking_runs", sa.Column("queue_class", sa.String(8)))
    op.add_column("check_jobs", sa.Column("failure_code", sa.String(64)))
    op.add_column("requested_jobs", sa.Column("error_code", sa.String(64)))
    op.add_column(
        "requested_jobs",
        sa.Column("delivery_no", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_check_constraint(
        "ck_requested_job_delivery_no", "requested_jobs", "delivery_no > 0"
    )
    op.drop_constraint("ck_job_status", "check_jobs", type_="check")
    op.create_check_constraint(
        "ck_job_status", "check_jobs", "status IN ('PENDING', 'SUCCEEDED', 'FAILED')"
    )
    op.create_check_constraint(
        "ck_job_failure",
        "check_jobs",
        "(status = 'FAILED') = (failure_code IS NOT NULL)",
    )
    op.drop_constraint("ck_run_status", "tracking_runs", type_="check")
    op.create_check_constraint(
        "ck_run_status",
        "tracking_runs",
        "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL_FAILED', 'FAILED')",
    )

    legacy_codes = {"yandex_maps": "fake_directory", "2gis_maps": "fake_catalog_3"}
    for catalog, capacity in catalog_capacities().items():
        op.execute(
            sa.text("""
            WITH sizing AS (
                SELECT run.id, count(job.id) AS total,
                    count(job.id) FILTER (WHERE job.status = 'PENDING') AS pending
                FROM tracking_runs AS run
                JOIN tracking_projects AS project ON project.id = run.project_id
                LEFT JOIN check_jobs AS job ON job.run_id = run.id
                WHERE run.status = 'RUNNING' AND project.catalog_code = :catalog
                GROUP BY run.id
            )
            UPDATE tracking_runs AS run SET
                queue_class = CASE WHEN sizing.total <= 1000 THEN 'small' ELSE 'bulk' END,
                deadline_at = statement_timestamp() + make_interval(secs => greatest(600,
                    ceil(1.5 * sizing.pending / CASE WHEN sizing.total <= 1000 THEN :small ELSE :bulk END)))
            FROM sizing WHERE sizing.id = run.id
        """).bindparams(
                catalog=legacy_codes.get(catalog.value, catalog.value),
                small=capacity.small,
                bulk=capacity.bulk,
            )
        )
    op.create_check_constraint(
        "ck_run_scheduling",
        "tracking_runs",
        "queue_class IN ('small', 'bulk') AND "
        "(status <> 'RUNNING' OR (deadline_at IS NOT NULL AND queue_class IS NOT NULL))",
    )
    op.create_index(
        "ix_run_running_deadline",
        "tracking_runs",
        ["deadline_at", "id"],
        postgresql_where=sa.text("status = 'RUNNING'"),
    )
    op.create_index(
        "ix_job_pending_run",
        "check_jobs",
        ["run_id"],
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.execute(REQUEUE)


def downgrade() -> None:
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM tracking_runs WHERE status = 'PARTIAL_FAILED')
                OR EXISTS (SELECT FROM check_jobs WHERE status = 'FAILED') THEN
                RAISE EXCEPTION 'Cannot downgrade to 0008 with PARTIAL_FAILED runs or FAILED checks';
            END IF;
        END $$
    """)
    op.execute(REQUEUE)
    op.drop_index("ix_job_pending_run", table_name="check_jobs")
    op.drop_index("ix_run_running_deadline", table_name="tracking_runs")
    op.drop_constraint("ck_run_scheduling", "tracking_runs", type_="check")
    op.drop_constraint("ck_run_status", "tracking_runs", type_="check")
    op.create_check_constraint(
        "ck_run_status",
        "tracking_runs",
        "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED')",
    )
    op.drop_constraint("ck_job_failure", "check_jobs", type_="check")
    op.drop_constraint("ck_job_status", "check_jobs", type_="check")
    op.create_check_constraint(
        "ck_job_status", "check_jobs", "status IN ('PENDING', 'SUCCEEDED')"
    )
    op.drop_constraint("ck_requested_job_delivery_no", "requested_jobs", type_="check")
    op.drop_column("requested_jobs", "delivery_no")
    op.drop_column("requested_jobs", "error_code")
    op.drop_column("check_jobs", "failure_code")
    op.drop_column("tracking_runs", "queue_class")
    op.drop_column("tracking_runs", "deadline_at")
