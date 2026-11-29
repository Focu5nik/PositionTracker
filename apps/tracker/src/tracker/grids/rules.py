GRID_SIZES = (3, 5, 7)
GRID_RADII_M = (100, 200, 500, 1000, 2000, 10_000)
GEOMETRY_VERSION = 1


def validate_grid_size(size: int) -> int:
    if type(size) is not int or size not in GRID_SIZES:
        raise ValueError("Grid size must be 3, 5 or 7")
    return size


def validate_radius(radius: float) -> int:
    if type(radius) not in (int, float) or radius not in GRID_RADII_M:
        raise ValueError(
            "Grid radius must be 100, 200, 500, 1000, 2000 or 10000 meters"
        )
    return int(radius)
