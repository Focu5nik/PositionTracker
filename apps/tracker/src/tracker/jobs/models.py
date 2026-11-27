from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..core.db import Base


class CheckJob(Base):
    __tablename__ = "check_jobs"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "location_id",
            "keyword_id",
            "row_no",
            "col_no",
            name="uq_check_job_logical",
        ),
        ForeignKeyConstraint(
            ["run_id", "config_id"],
            ["tracking_runs.id", "tracking_runs.config_id"],
            name="fk_job_run_config",
        ),
        ForeignKeyConstraint(
            ["config_id", "keyword_id"],
            ["project_keywords.config_id", "project_keywords.id"],
            name="fk_job_keyword_config",
        ),
        ForeignKeyConstraint(
            ["run_id", "location_id", "grid_id"],
            [
                "run_locations.run_id",
                "run_locations.location_id",
                "run_locations.grid_id",
            ],
            name="fk_job_run_location_grid",
        ),
        ForeignKeyConstraint(
            ["grid_id", "row_no", "col_no"],
            ["geo_points.grid_id", "geo_points.row_no", "geo_points.col_no"],
            name="fk_job_geo_point",
        ),
        CheckConstraint("status = 'PENDING'", name="ck_job_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    run_id: Mapped[UUID]
    location_id: Mapped[int] = mapped_column(BigInteger)
    config_id: Mapped[UUID]
    keyword_id: Mapped[UUID]
    grid_id: Mapped[UUID]
    row_no: Mapped[int]
    col_no: Mapped[int]
    status: Mapped[str] = mapped_column(String(16))
