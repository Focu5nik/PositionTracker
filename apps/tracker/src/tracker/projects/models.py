from __future__ import annotations

from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    and_,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class TrackingProject(Base):
    __tablename__ = "tracking_projects"
    __table_args__ = (
        Index("ix_tracking_projects_tenant_id_id", "tenant_id", "id"),
        CheckConstraint(
            "tenant_id > 0 AND company_id > 0", name="ck_project_catalog_ids"
        ),
        CheckConstraint("config_version > 0", name="ck_project_config_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger)
    company_id: Mapped[int] = mapped_column(BigInteger)
    config_version: Mapped[int] = mapped_column(BigInteger)
    versions: Mapped[list[ProjectConfigVersion]] = relationship(
        back_populates="project",
        passive_deletes="all",
        lazy="raise",
    )
    current_config: Mapped[ProjectConfigVersion] = relationship(
        primaryjoin=lambda: and_(
            TrackingProject.id == ProjectConfigVersion.project_id,
            TrackingProject.config_version == ProjectConfigVersion.version,
        ),
        uselist=False,
        viewonly=True,
        lazy="raise",
    )


class ProjectConfigVersion(Base):
    __tablename__ = "project_config_versions"
    __table_args__ = (
        CheckConstraint("version > 0", name="ck_config_version"),
        CheckConstraint("grid_size IN (3, 5, 7)", name="ck_config_grid_size"),
        CheckConstraint(
            "radius_m > 0 AND radius_m < CAST('Infinity' AS DOUBLE PRECISION)",
            name="ck_config_radius_m",
        ),
        CheckConstraint("platform = 'fake_maps'", name="ck_config_platform"),
        CheckConstraint("schedule_mode = 'manual'", name="ck_config_schedule_mode"),
    )

    project_id: Mapped[UUID] = mapped_column(
        ForeignKey("tracking_projects.id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    grid_size: Mapped[int]
    radius_m: Mapped[float] = mapped_column(Float(53))
    platform: Mapped[str] = mapped_column(String(32))
    schedule_mode: Mapped[str] = mapped_column(String(16))
    project: Mapped[TrackingProject] = relationship(
        back_populates="versions", lazy="raise"
    )
    keywords: Mapped[list[ProjectKeyword]] = relationship(
        cascade="all, delete-orphan", order_by="ProjectKeyword.position", lazy="raise"
    )
    locations: Mapped[list[ProjectLocation]] = relationship(
        cascade="all, delete-orphan", order_by="ProjectLocation.position", lazy="raise"
    )


class ProjectKeyword(Base):
    __tablename__ = "project_keywords"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "version"],
            ["project_config_versions.project_id", "project_config_versions.version"],
            name="fk_keyword_config_version",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "project_id", "version", "position", name="uq_keyword_position"
        ),
        CheckConstraint("position >= 0", name="ck_keyword_position"),
        CheckConstraint("char_length(text) > 0", name="ck_keyword_text"),
    )

    project_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    text: Mapped[str] = mapped_column(String(200), primary_key=True)
    position: Mapped[int]


class ProjectLocation(Base):
    __tablename__ = "project_locations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["project_id", "version"],
            ["project_config_versions.project_id", "project_config_versions.version"],
            name="fk_location_config_version",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "project_id", "version", "position", name="uq_location_position"
        ),
        CheckConstraint("position >= 0", name="ck_location_position"),
        CheckConstraint(
            "location_id > 0 AND catalog_version > 0", name="ck_location_catalog_ids"
        ),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="ck_location_latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="ck_location_longitude"),
    )

    project_id: Mapped[UUID] = mapped_column(primary_key=True)
    version: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    location_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    position: Mapped[int]
    external_place_id: Mapped[str] = mapped_column(String(255))
    latitude: Mapped[float] = mapped_column(Float(53))
    longitude: Mapped[float] = mapped_column(Float(53))
    catalog_version: Mapped[int] = mapped_column(BigInteger)
