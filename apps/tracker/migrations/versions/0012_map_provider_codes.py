"""Rename catalog codes and redeliver checks bound to retired queues."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

RENAMES = {"fake_directory": "yandex_maps", "fake_catalog_3": "2gis_maps"}


def rename_catalogs(renames: dict[str, str]) -> None:
    op.drop_constraint("ck_project_catalog_code", "tracking_projects", type_="check")
    for old, new in renames.items():
        op.execute(
            sa.text(
                "UPDATE tracking_projects SET catalog_code = :new WHERE catalog_code = :old"
            ).bindparams(old=old, new=new)
        )
    op.create_check_constraint(
        "ck_project_catalog_code",
        "tracking_projects",
        sa.column("catalog_code").in_(["fake_maps", *renames.values()]),
    )
    op.execute("""
        UPDATE requested_jobs AS request
        SET published_at = NULL, delivery_no = request.delivery_no + 1
        FROM check_jobs AS job
        JOIN tracking_runs AS run ON run.id = job.run_id
        JOIN tracking_projects AS project ON project.id = run.project_id
        WHERE request.check_id = job.id AND request.attempt_no = job.attempt_no
          AND job.status = 'PENDING' AND project.catalog_code <> 'fake_maps'
    """)


def upgrade() -> None:
    rename_catalogs(RENAMES)


def downgrade() -> None:
    rename_catalogs({new: old for old, new in RENAMES.items()})
