from sqlalchemy import CTE, select

from .models import GeoPoint, LocationGrid


def report_points(locations: CTE) -> CTE:
    return (
        select(
            locations.c.location_id,
            LocationGrid.id.label("grid_id"),
            LocationGrid.grid_size,
            LocationGrid.radius_m,
            GeoPoint.row_no,
            GeoPoint.col_no,
            GeoPoint.latitude,
            GeoPoint.longitude,
        )
        .select_from(locations)
        .join(LocationGrid, LocationGrid.id == locations.c.grid_id)
        .join(GeoPoint, GeoPoint.grid_id == LocationGrid.id)
        .cte("report_points")
    )
