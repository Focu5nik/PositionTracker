from __future__ import annotations

from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    String,
    UniqueConstraint,
    and_,
)
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from ..core.db import Base


class TrackingProject(Base):
    __tablename__ = "tracking_projects"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "company_id", "catalog_code", name="uq_project_catalog"
        ),
        CheckConstraint(
            "tenant_id > 0 AND company_id > 0", name="ck_project_catalog_ids"
        ),
        CheckConstraint(
            "catalog_code IN ('fake_maps', 'fake_directory', 'fake_catalog_3')",
            name="ck_project_catalog_code",
        ),
        ForeignKeyConstraint(
            ["id", "config_version"],
            [
                "project_config_versions.project_id",
                "project_config_versions.version_no",
            ],
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
            name="fk_project_current_version",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger)
    company_id: Mapped[int] = mapped_column(BigInteger)
    catalog_code: Mapped[str] = mapped_column(String(32))
    config_version: Mapped[int] = mapped_column(BigInteger)
    current_config: Mapped[ProjectConfigVersion] = relationship(
        primaryjoin=lambda: and_(
            TrackingProject.id == foreign(ProjectConfigVersion.project_id),
            TrackingProject.config_version == ProjectConfigVersion.version_no,
        ),
        uselist=False,
        viewonly=True,
        lazy="raise",
    )


class ProjectConfigVersion(Base):
    __tablename__ = "project_config_versions"
    __table_args__ = (
        UniqueConstraint("project_id", "version_no", name="uq_config_project_version"),
        UniqueConstraint("project_id", "id", name="uq_config_project_id"),
        CheckConstraint("version_no > 0", name="ck_config_version"),
        CheckConstraint("grid_size IN (3, 5, 7)", name="ck_config_grid_size"),
        CheckConstraint(
            "radius_m IN (100, 200, 500, 1000, 2000, 10000)", name="ck_config_radius_m"
        ),
        CheckConstraint("geometry_version > 0", name="ck_config_geometry_version"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("tracking_projects.id"))
    version_no: Mapped[int] = mapped_column(BigInteger)
    grid_size: Mapped[int]
    radius_m: Mapped[int]
    geometry_version: Mapped[int]
    keywords: Mapped[list[ProjectKeyword]] = relationship(
        order_by="ProjectKeyword.text", lazy="raise"
    )


class ProjectKeyword(Base):
    __tablename__ = "project_keywords"
    __table_args__ = (
        UniqueConstraint("config_id", "text", name="uq_keyword_config_text"),
        UniqueConstraint("config_id", "id", name="uq_keyword_config_id"),
        CheckConstraint("length(text) > 0", name="ck_keyword_text"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    config_id: Mapped[UUID] = mapped_column(ForeignKey("project_config_versions.id"))
    text: Mapped[str] = mapped_column(String(200))
