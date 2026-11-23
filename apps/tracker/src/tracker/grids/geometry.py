from dataclasses import dataclass
from math import atan2, degrees, hypot

from geographiclib.geodesic import Geodesic

from ..domain.grid import MAX_RADIUS_M, MIN_RADIUS_M, validate_grid_size


@dataclass(frozen=True)
class GeoPoint:
    row: int
    col: int
    latitude: float
    longitude: float
    key: str


def build_grid(
    center_lat: float, center_lon: float, size: int, radius_m: float
) -> list[GeoPoint]:
    if type(center_lat) not in (int, float) or not -90 <= center_lat <= 90:
        raise ValueError("Center latitude must be between -90 and 90")
    if type(center_lon) not in (int, float) or not -180 <= center_lon <= 180:
        raise ValueError("Center longitude must be between -180 and 180")
    validate_grid_size(size)
    if (
        type(radius_m) not in (int, float)
        or not MIN_RADIUS_M <= radius_m <= MAX_RADIUS_M
    ):
        raise ValueError(
            f"Grid radius must be between {MIN_RADIUS_M} and {MAX_RADIUS_M} meters"
        )

    middle = size // 2
    step = radius_m / middle
    points = []
    for row in range(size):
        north = (middle - row) * step
        for col in range(size):
            east = (col - middle) * step
            if row == col == middle:
                latitude, longitude = center_lat, center_lon
            else:
                azimuth = degrees(atan2(east, north))
                distance = hypot(east, north)
                destination = Geodesic.WGS84.Direct(
                    center_lat, center_lon, azimuth, distance
                )
                latitude = float(destination["lat2"])
                longitude = float(destination["lon2"])
                if longitude == 180:
                    longitude = -180.0
            points.append(GeoPoint(row, col, latitude, longitude, f"{row}:{col}"))
    return points
