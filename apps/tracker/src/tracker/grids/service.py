from dataclasses import asdict, dataclass
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from ..domain.grid import GEOMETRY_VERSION
from .geometry import build_grid
from .models import GeoPoint, LocationGrid


@dataclass(frozen=True, order=True)
class GridKey:
    tenant_id: int
    company_id: int
    location_id: int
    center_lat_e6: int
    center_lon_e6: int
    radius_m: int
    grid_size: int
    geometry_version: int


def read_point_coordinates(
    session: Session, grid_id: UUID, row_no: int, col_no: int
) -> tuple[float, float]:
    result = session.execute(
        select(GeoPoint.latitude, GeoPoint.longitude).filter_by(
            grid_id=grid_id, row_no=row_no, col_no=col_no
        )
    )
    latitude, longitude = result.one()
    return latitude, longitude


async def ensure_grid(session: AsyncSession, key: GridKey) -> UUID:
    fields = asdict(key)
    lookup = select(LocationGrid.id).filter_by(**fields)
    existing = await session.scalar(lookup)
    if existing is not None:
        return existing

    if key.geometry_version != GEOMETRY_VERSION:
        raise ValueError("Unsupported geometry version")
    grid_id = await session.scalar(
        pg_insert(LocationGrid)
        .values(id=uuid4(), **fields)
        .on_conflict_do_nothing(constraint="uq_location_grid_key")
        .returning(LocationGrid.id)
    )
    if grid_id is None:
        return (await session.scalars(lookup)).one()

    points = build_grid(
        key.center_lat_e6 / 1_000_000,
        key.center_lon_e6 / 1_000_000,
        key.grid_size,
        key.radius_m,
    )
    await session.execute(
        insert(GeoPoint),
        [
            dict(
                grid_id=grid_id,
                row_no=point.row,
                col_no=point.col,
                latitude=point.latitude,
                longitude=point.longitude,
            )
            for point in points
        ],
    )
    return cast(UUID, grid_id)
