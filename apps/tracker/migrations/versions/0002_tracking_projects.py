"""tracking_projects

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tracking_projects",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.BigInteger(), nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("config_version", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("config_version > 0", name="ck_project_config_version"),
        sa.CheckConstraint(
            "tenant_id > 0 AND company_id > 0", name="ck_project_catalog_ids"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_tracking_projects_tenant_id_id",
        "tracking_projects",
        ["tenant_id", "id"],
        unique=False,
    )
    op.create_table(
        "project_config_versions",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("grid_size", sa.Integer(), nullable=False),
        sa.Column("radius_m", sa.Float(precision=53), nullable=False),
        sa.Column("platform", sa.String(length=32), nullable=False),
        sa.Column("schedule_mode", sa.String(length=16), nullable=False),
        sa.CheckConstraint("platform = 'fake_maps'", name="ck_config_platform"),
        sa.CheckConstraint(
            "radius_m > 0 AND radius_m < CAST('Infinity' AS DOUBLE PRECISION)",
            name="ck_config_radius_m",
        ),
        sa.CheckConstraint("schedule_mode = 'manual'", name="ck_config_schedule_mode"),
        sa.CheckConstraint("grid_size IN (3, 5, 7)", name="ck_config_grid_size"),
        sa.CheckConstraint("version > 0", name="ck_config_version"),
        sa.ForeignKeyConstraint(
            ["project_id"], ["tracking_projects.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("project_id", "version"),
    )
    op.create_table(
        "project_keywords",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("text", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint("char_length(text) > 0", name="ck_keyword_text"),
        sa.CheckConstraint("position >= 0", name="ck_keyword_position"),
        sa.ForeignKeyConstraint(
            ["project_id", "version"],
            ["project_config_versions.project_id", "project_config_versions.version"],
            name="fk_keyword_config_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "version", "text"),
        sa.UniqueConstraint(
            "project_id", "version", "position", name="uq_keyword_position"
        ),
    )
    op.create_table(
        "project_locations",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("external_place_id", sa.String(length=255), nullable=False),
        sa.Column("latitude", sa.Float(precision=53), nullable=False),
        sa.Column("longitude", sa.Float(precision=53), nullable=False),
        sa.Column("catalog_version", sa.BigInteger(), nullable=False),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_location_latitude"),
        sa.CheckConstraint(
            "location_id > 0 AND catalog_version > 0", name="ck_location_catalog_ids"
        ),
        sa.CheckConstraint(
            "longitude BETWEEN -180 AND 180", name="ck_location_longitude"
        ),
        sa.CheckConstraint("position >= 0", name="ck_location_position"),
        sa.ForeignKeyConstraint(
            ["project_id", "version"],
            ["project_config_versions.project_id", "project_config_versions.version"],
            name="fk_location_config_version",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("project_id", "version", "location_id"),
        sa.UniqueConstraint(
            "project_id", "version", "position", name="uq_location_position"
        ),
    )


def downgrade() -> None:
    op.drop_table("project_locations")
    op.drop_table("project_keywords")
    op.drop_table("project_config_versions")
    op.drop_index("ix_tracking_projects_tenant_id_id", table_name="tracking_projects")
    op.drop_table("tracking_projects")
