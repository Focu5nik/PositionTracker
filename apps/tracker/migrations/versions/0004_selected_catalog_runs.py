"""Selected catalog runs and shared grids.

Revision ID: 0004
Revises: 0003
"""

from importlib import import_module

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def require_empty(direction: str) -> None:
    op.execute("LOCK TABLE tracking_projects, tracking_runs IN ACCESS EXCLUSIVE MODE")
    op.execute(f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM tracking_projects) OR EXISTS (SELECT 1 FROM tracking_runs) THEN
                RAISE EXCEPTION 'Tracker {direction} requires an empty schema. Keep the existing database and use a fresh database for the target version.';
            END IF;
        END $$;
    """)


def upgrade() -> None:
    require_empty("v0.7 upgrade")
    for table in (
        "tracking_runs",
        "project_locations",
        "project_keywords",
        "project_config_versions",
        "tracking_projects",
    ):
        op.drop_table(table)

    op.execute("""
        CREATE TABLE tracking_projects (
            id UUID PRIMARY KEY,
            tenant_id BIGINT NOT NULL,
            company_id BIGINT NOT NULL,
            catalog_code VARCHAR(32) NOT NULL,
            config_version BIGINT NOT NULL,
            CONSTRAINT uq_project_catalog UNIQUE (tenant_id, company_id, catalog_code),
            CONSTRAINT ck_project_catalog_ids CHECK (tenant_id > 0 AND company_id > 0),
            CONSTRAINT ck_project_catalog_code CHECK (catalog_code IN ('fake_maps', 'fake_directory', 'fake_catalog_3'))
        )
    """)
    op.execute("""
        CREATE TABLE project_config_versions (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL REFERENCES tracking_projects (id),
            version_no BIGINT NOT NULL,
            grid_size INTEGER NOT NULL,
            radius_m INTEGER NOT NULL,
            geometry_version INTEGER NOT NULL,
            CONSTRAINT uq_config_project_version UNIQUE (project_id, version_no),
            CONSTRAINT uq_config_project_id UNIQUE (project_id, id),
            CONSTRAINT ck_config_version CHECK (version_no > 0),
            CONSTRAINT ck_config_grid_size CHECK (grid_size IN (3, 5, 7)),
            CONSTRAINT ck_config_radius_m CHECK (radius_m IN (100, 200, 500, 1000, 2000, 10000)),
            CONSTRAINT ck_config_geometry_version CHECK (geometry_version > 0)
        )
    """)
    op.create_foreign_key(
        "fk_project_current_version",
        "tracking_projects",
        "project_config_versions",
        ["id", "config_version"],
        ["project_id", "version_no"],
        deferrable=True,
        initially="DEFERRED",
    )
    op.execute("""
        CREATE TABLE project_keywords (
            id UUID PRIMARY KEY,
            config_id UUID NOT NULL REFERENCES project_config_versions (id),
            text VARCHAR(200) NOT NULL,
            CONSTRAINT uq_keyword_config_text UNIQUE (config_id, text),
            CONSTRAINT uq_keyword_config_id UNIQUE (config_id, id),
            CONSTRAINT ck_keyword_text CHECK (length(text) > 0)
        )
    """)
    op.execute("""
        CREATE TABLE tracking_runs (
            id UUID PRIMARY KEY,
            project_id UUID NOT NULL,
            config_id UUID NOT NULL,
            idempotency_key VARCHAR(128) NOT NULL,
            status VARCHAR(16) NOT NULL,
            scheduled_at TIMESTAMPTZ NOT NULL,
            accepted_at TIMESTAMPTZ NOT NULL,
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            CONSTRAINT fk_run_config_version FOREIGN KEY (project_id, config_id)
                REFERENCES project_config_versions (project_id, id),
            CONSTRAINT uq_run_project_key UNIQUE (project_id, idempotency_key),
            CONSTRAINT uq_run_id_config UNIQUE (id, config_id),
            CONSTRAINT ck_run_status CHECK (status IN ('PENDING', 'RUNNING', 'COMPLETED', 'FAILED'))
        )
    """)
    op.execute("""
        CREATE TABLE location_grids (
            id UUID PRIMARY KEY,
            tenant_id BIGINT NOT NULL,
            company_id BIGINT NOT NULL,
            location_id BIGINT NOT NULL,
            center_lat_e6 INTEGER NOT NULL,
            center_lon_e6 INTEGER NOT NULL,
            radius_m INTEGER NOT NULL,
            grid_size INTEGER NOT NULL,
            geometry_version INTEGER NOT NULL,
            CONSTRAINT uq_location_grid_key UNIQUE (
                tenant_id, company_id, location_id, center_lat_e6, center_lon_e6, radius_m, grid_size, geometry_version
            ),
            CONSTRAINT ck_grid_owner CHECK (tenant_id > 0 AND company_id > 0 AND location_id > 0),
            CONSTRAINT ck_grid_lat CHECK (center_lat_e6 BETWEEN -90000000 AND 90000000),
            CONSTRAINT ck_grid_lon CHECK (center_lon_e6 BETWEEN -180000000 AND 180000000),
            CONSTRAINT ck_grid_radius CHECK (radius_m IN (100, 200, 500, 1000, 2000, 10000)),
            CONSTRAINT ck_grid_size CHECK (grid_size IN (3, 5, 7)),
            CONSTRAINT ck_grid_geometry CHECK (geometry_version > 0)
        )
    """)
    op.execute("""
        CREATE TABLE geo_points (
            grid_id UUID NOT NULL REFERENCES location_grids (id),
            row_no INTEGER NOT NULL,
            col_no INTEGER NOT NULL,
            latitude DOUBLE PRECISION NOT NULL,
            longitude DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (grid_id, row_no, col_no)
        )
    """)
    op.execute("""
        CREATE TABLE run_locations (
            run_id UUID NOT NULL REFERENCES tracking_runs (id),
            location_id BIGINT NOT NULL,
            grid_id UUID REFERENCES location_grids (id),
            external_place_id VARCHAR(255),
            PRIMARY KEY (run_id, location_id),
            CONSTRAINT uq_run_location_grid UNIQUE (run_id, location_id, grid_id),
            CONSTRAINT ck_run_location_listing CHECK (
                (grid_id IS NULL AND external_place_id IS NULL) OR
                (grid_id IS NOT NULL AND external_place_id IS NOT NULL AND length(external_place_id) > 0)
            )
        )
    """)
    op.execute("""
        CREATE TABLE check_jobs (
            id UUID PRIMARY KEY,
            run_id UUID NOT NULL,
            location_id BIGINT NOT NULL,
            config_id UUID NOT NULL,
            keyword_id UUID NOT NULL,
            grid_id UUID NOT NULL,
            row_no INTEGER NOT NULL,
            col_no INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL,
            CONSTRAINT uq_check_job_logical UNIQUE (run_id, location_id, keyword_id, row_no, col_no),
            CONSTRAINT fk_job_run_config FOREIGN KEY (run_id, config_id) REFERENCES tracking_runs (id, config_id),
            CONSTRAINT fk_job_keyword_config FOREIGN KEY (config_id, keyword_id) REFERENCES project_keywords (config_id, id),
            CONSTRAINT fk_job_run_location_grid FOREIGN KEY (run_id, location_id, grid_id)
                REFERENCES run_locations (run_id, location_id, grid_id),
            CONSTRAINT fk_job_geo_point FOREIGN KEY (grid_id, row_no, col_no) REFERENCES geo_points (grid_id, row_no, col_no),
            CONSTRAINT ck_job_status CHECK (status = 'PENDING')
        )
    """)


def downgrade() -> None:
    require_empty("v0.7 downgrade")
    op.execute("LOCK TABLE location_grids IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM location_grids) THEN
                RAISE EXCEPTION 'Tracker v0.7 downgrade requires an empty grid table.';
            END IF;
        END $$;
    """)
    op.drop_constraint(
        "fk_project_current_version", "tracking_projects", type_="foreignkey"
    )
    for table in (
        "check_jobs",
        "run_locations",
        "geo_points",
        "location_grids",
        "tracking_runs",
        "project_keywords",
        "project_config_versions",
        "tracking_projects",
    ):
        op.drop_table(table)

    import_module("apps.tracker.migrations.versions.0002_tracking_projects").upgrade()
    import_module("apps.tracker.migrations.versions.0003_tracking_runs").upgrade()
