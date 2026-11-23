from datetime import datetime
from typing import Literal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..models import Base, ProjectConfigVersion


class TrackingRun(Base):
    __tablename__ = "tracking_runs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "config_version"],
            ["project_config_versions.project_id", "project_config_versions.version"],
            name="fk_run_config_version",
        ),
        UniqueConstraint("project_id", "idempotency_key", name="uq_run_project_key"),
        CheckConstraint("status = 'PENDING'", name="ck_run_status"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID]
    idempotency_key: Mapped[str] = mapped_column(String(128))
    status: Mapped[Literal["PENDING"]] = mapped_column(String(16))
    config_version: Mapped[int] = mapped_column(BigInteger)
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    
    config: Mapped[ProjectConfigVersion] = relationship(lazy="raise")
