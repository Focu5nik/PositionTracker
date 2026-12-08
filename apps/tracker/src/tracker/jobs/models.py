from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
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
        CheckConstraint(
            "status IN ('PENDING', 'SUCCEEDED', 'FAILED')",
            name="ck_job_status",
        ),
        CheckConstraint("attempt_no > 0", name="ck_job_attempt_no"),
        CheckConstraint(
            "(status = 'FAILED') = (failure_code IS NOT NULL)", name="ck_job_failure"
        ),
        Index(
            "ix_job_pending_run", "run_id", postgresql_where=text("status = 'PENDING'")
        ),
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
    attempt_no: Mapped[int] = mapped_column(server_default="1")
    failure_code: Mapped[str | None] = mapped_column(String(64))


class RequestedJob(Base):
    __tablename__ = "requested_jobs"
    __table_args__ = (
        CheckConstraint("attempt_no > 0", name="ck_requested_job_attempt_no"),
        CheckConstraint("delivery_no > 0", name="ck_requested_job_delivery_no"),
        Index(
            "ix_requested_job_unpublished",
            "available_at",
            "check_id",
            "attempt_no",
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    check_id: Mapped[UUID] = mapped_column(
        ForeignKey("check_jobs.id"), primary_key=True
    )
    attempt_no: Mapped[int] = mapped_column(primary_key=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_no: Mapped[int] = mapped_column(server_default="1")
    error_code: Mapped[str | None] = mapped_column(String(64))


class PositionObservation(Base):
    __tablename__ = "position_observations"
    __table_args__ = (
        CheckConstraint(
            "(outcome = 'FOUND' AND rank IS NOT NULL AND rank >= 1) OR "
            "(outcome IN ('NOT_FOUND', 'NO_DATA', 'AMBIGUOUS') AND rank IS NULL)",
            name="ck_position_observation_outcome_rank",
        ),
    )

    check_id: Mapped[UUID] = mapped_column(
        ForeignKey("check_jobs.id"), primary_key=True
    )
    result_version: Mapped[int] = mapped_column(server_default="1")
    outcome: Mapped[str] = mapped_column(String(16))
    rank: Mapped[int | None]
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_method: Mapped[str] = mapped_column(String(64))
