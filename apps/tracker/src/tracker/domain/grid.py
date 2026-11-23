GRID_SIZES = (3, 5, 7)
MIN_RADIUS_M = 100
MAX_RADIUS_M = 10_000


def validate_grid_size(size: int) -> int:
    if type(size) is not int or size not in GRID_SIZES:
        raise ValueError("Grid size must be 3, 5 or 7")
    return size
