from __future__ import annotations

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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ...core.db import Base
from ...grids.models import LocationGrid
from ..models import ProjectConfigVersion


class TrackingRun(Base):
    __tablename__ = "tracking_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "config_id"],
            ["project_config_versions.project_id", "project_config_versions.id"],
            name="fk_run_config_version",
        ),
        UniqueConstraint("project_id", "idempotency_key", name="uq_run_project_key"),
        UniqueConstraint("id", "config_id", name="uq_run_id_config"),
        CheckConstraint(
            "status IN ('PENDING', 'RUNNING', 'COMPLETED', 'PARTIAL_FAILED', 'FAILED')",
            name="ck_run_status",
        ),
        CheckConstraint(
            "queue_class IN ('small', 'bulk') AND "
            "(status <> 'RUNNING' OR (deadline_at IS NOT NULL AND queue_class IS NOT NULL))",
            name="ck_run_scheduling",
        ),
        Index(
            "ix_run_running_deadline",
            "deadline_at",
            "id",
            postgresql_where=text("status = 'RUNNING'"),
        ),
        Index(
            "ix_run_pending_planning",
            "accepted_at",
            "id",
            postgresql_where=text("status = 'PENDING'"),
        ),
        Index(
            "ix_run_project_history",
            "project_id",
            text("accepted_at DESC"),
            text("id DESC"),
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID]
    config_id: Mapped[UUID]
    idempotency_key: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16))
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queue_class: Mapped[str | None] = mapped_column(String(8))

    config: Mapped[ProjectConfigVersion] = relationship(lazy="raise")
    locations: Mapped[list[RunLocation]] = relationship(
        order_by="RunLocation.location_id", lazy="raise"
    )


class RunLocation(Base):
    __tablename__ = "run_locations"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "location_id", "grid_id", name="uq_run_location_grid"
        ),
        CheckConstraint(
            "(grid_id IS NULL AND external_place_id IS NULL) OR "
            "(grid_id IS NOT NULL AND external_place_id IS NOT NULL AND length(external_place_id) > 0)",
            name="ck_run_location_listing",
        ),
    )
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("tracking_runs.id"), primary_key=True
    )
    location_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    grid_id: Mapped[UUID | None] = mapped_column(ForeignKey("location_grids.id"))
    external_place_id: Mapped[str | None] = mapped_column(String(255))

    grid: Mapped[LocationGrid | None] = relationship(lazy="raise")
