import json
from math import cos, radians, sin, sqrt
from pathlib import Path

import pytest
from geographiclib.geodesic import Geodesic

from apps.tracker.src.tracker.grids.geometry import build_grid

pytestmark = pytest.mark.fast


@pytest.mark.parametrize("size", [3, 5, 7])
@pytest.mark.parametrize("location_id", [101, 102, 103])
def test_demo_grid_preserves_center_and_orders_distinct_points(size, location_id):
    fixture = json.loads(Path("fixtures/companies.json").read_text())
    (location,) = (
        row for row in fixture["locations"] if row["location_id"] == location_id
    )
    center = (location["latitude"], location["longitude"])
    points = build_grid(*center, size, 2000)

    assert len(points) == size**2
    assert [(point.row, point.col) for point in points] == [
        (row, col) for row in range(size) for col in range(size)
    ]
    assert [point.key for point in points] == [
        f"{row}:{col}" for row in range(size) for col in range(size)
    ]
    assert len({(point.latitude, point.longitude) for point in points}) == size**2
    middle = points[size**2 // 2]
    assert (middle.latitude, middle.longitude) == center
    assert points == build_grid(*center, size, 2000)


@pytest.mark.parametrize(
    ("center", "radius_m"),
    [
        ((55.7558, 37.6176), 2000),
        ((89.999, 179.999), 2000),
        ((90, 40), 2000),
        ((-90, -180), 2000),
        ((-89.9999999, 179.9999999), 100),
        ((0, 180), 10_000),
    ],
)
def test_inverse_geodesic_recovers_square_offsets(center, radius_m):
    points = build_grid(*center, 7, radius_m)
    assert len({(point.latitude, point.longitude) for point in points}) == 49
    assert (points[24].latitude, points[24].longitude) == center

    distances = []
    for point in points:
        assert -90 <= point.latitude <= 90
        assert -180 <= point.longitude <= 180
        inverse = Geodesic.WGS84.Inverse(*center, point.latitude, point.longitude)
        distance = inverse["s12"]
        distances.append(distance)
        azimuth = radians(inverse["azi1"])
        assert distance * cos(azimuth) == pytest.approx(
            (3 - point.row) * radius_m / 3, abs=1e-6
        )
        assert distance * sin(azimuth) == pytest.approx(
            (point.col - 3) * radius_m / 3, abs=1e-6
        )

    assert distances == pytest.approx(distances[::-1], abs=1e-6)
    assert [distances[index] for index in (3, 21, 27, 45)] == pytest.approx(
        [radius_m] * 4, abs=1e-6
    )
    assert [distances[index] for index in (0, 6, 42, 48)] == pytest.approx(
        [sqrt(2) * radius_m] * 4, abs=1e-6
    )


def test_grid_wraps_across_antimeridian():
    points = build_grid(0, 179.999, 3, 2000)
    assert 0 < points[3].longitude < points[4].longitude
    assert -180 < points[5].longitude < 0


@pytest.mark.parametrize("radius_m", [100, 200, 500, 1000, 2000, 10_000])
def test_build_grid_accepts_discrete_radii(radius_m):
    assert len(build_grid(55.7558, 37.6176, 3, radius_m)) == 9


@pytest.mark.parametrize(
    "override",
    [
        {"center_lat": 90.001},
        {"center_lat": float("nan")},
        {"center_lat": True},
        {"center_lon": -180.001},
        {"center_lon": float("inf")},
        {"size": 4},
        {"size": 5.0},
        {"radius_m": 0},
        {"radius_m": 99.999},
        {"radius_m": 150},
        {"radius_m": 300},
        {"radius_m": 750},
        {"radius_m": 1500},
        {"radius_m": 6000},
        {"radius_m": 10_000.001},
        {"radius_m": float("inf")},
    ],
)
def test_build_grid_rejects_invalid_input(override):
    data = {"center_lat": 55.7558, "center_lon": 37.6176, "size": 5, "radius_m": 2000}
    with pytest.raises(ValueError):
        build_grid(**(data | override))
