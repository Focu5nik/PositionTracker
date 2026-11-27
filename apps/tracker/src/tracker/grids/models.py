from __future__ import annotations

from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, Float, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..core.db import Base

GRID_KEY_FIELDS = (
    "tenant_id",
    "company_id",
    "location_id",
    "center_lat_e6",
    "center_lon_e6",
    "radius_m",
    "grid_size",
    "geometry_version",
)


class LocationGrid(Base):
    __tablename__ = "location_grids"
    __table_args__ = (
        UniqueConstraint(*GRID_KEY_FIELDS, name="uq_location_grid_key"),
        CheckConstraint(
            "tenant_id > 0 AND company_id > 0 AND location_id > 0", name="ck_grid_owner"
        ),
        CheckConstraint(
            "center_lat_e6 BETWEEN -90000000 AND 90000000", name="ck_grid_lat"
        ),
        CheckConstraint(
            "center_lon_e6 BETWEEN -180000000 AND 180000000", name="ck_grid_lon"
        ),
        CheckConstraint(
            "radius_m IN (100, 200, 500, 1000, 2000, 10000)", name="ck_grid_radius"
        ),
        CheckConstraint("grid_size IN (3, 5, 7)", name="ck_grid_size"),
        CheckConstraint("geometry_version > 0", name="ck_grid_geometry"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    tenant_id: Mapped[int] = mapped_column(BigInteger)
    company_id: Mapped[int] = mapped_column(BigInteger)
    location_id: Mapped[int] = mapped_column(BigInteger)
    center_lat_e6: Mapped[int]
    center_lon_e6: Mapped[int]
    radius_m: Mapped[int]
    grid_size: Mapped[int]
    geometry_version: Mapped[int]


class GeoPoint(Base):
    __tablename__ = "geo_points"

    grid_id: Mapped[UUID] = mapped_column(
        ForeignKey("location_grids.id"), primary_key=True
    )
    row_no: Mapped[int] = mapped_column(primary_key=True)
    col_no: Mapped[int] = mapped_column(primary_key=True)
    latitude: Mapped[float] = mapped_column(Float(53))
    longitude: Mapped[float] = mapped_column(Float(53))
