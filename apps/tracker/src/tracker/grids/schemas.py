from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ..domain.grid import MAX_RADIUS_M, MIN_RADIUS_M, validate_grid_size
from .geometry import GeoPoint

Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]


class GridPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    center_lat: Latitude
    center_lon: Longitude
    size: Annotated[int, Field(strict=True), AfterValidator(validate_grid_size)]
    radius_m: Annotated[
        float, Field(strict=True, ge=MIN_RADIUS_M, le=MAX_RADIUS_M, allow_inf_nan=False)
    ]


class GridPreviewResponse(BaseModel):
    points: list[GeoPoint]
