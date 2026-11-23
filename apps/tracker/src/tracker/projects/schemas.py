from enum import StrEnum
from typing import Annotated, Literal, NotRequired, TypedDict
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    with_config,
)

from apps.tracker_contract import MAX_TENANT_ID

from ..domain.grid import MAX_RADIUS_M, MIN_RADIUS_M, validate_grid_size

MAX_KEYWORDS = 50
CatalogId = Annotated[int, Field(strict=True, gt=0, le=MAX_TENANT_ID)]
Latitude = Annotated[float, Field(strict=True, ge=-90, le=90, allow_inf_nan=False)]
Longitude = Annotated[float, Field(strict=True, ge=-180, le=180, allow_inf_nan=False)]


def normalize_keyword(value: object) -> object:
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("Keyword must not contain a NUL character")
        return " ".join(value.split())
    return value


def require_unique[T](values: list[T]) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError("Items must be unique")
    return values


Keyword = Annotated[
    str, Field(min_length=1, max_length=200), BeforeValidator(normalize_keyword)
]
Keywords = Annotated[
    list[Keyword],
    Field(min_length=1, max_length=MAX_KEYWORDS),
    AfterValidator(require_unique),
]
LocationIds = Annotated[
    list[CatalogId], Field(min_length=1), AfterValidator(require_unique)
]


class Platform(StrEnum):
    FAKE_MAPS = "fake_maps"


Platforms = Annotated[list[Platform], Field(min_length=1, max_length=1)]


class Grid(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: Annotated[int, Field(strict=True), AfterValidator(validate_grid_size)]
    radius_m: Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]


class GridWrite(Grid):
    radius_m: Annotated[
        float, Field(strict=True, ge=MIN_RADIUS_M, le=MAX_RADIUS_M, allow_inf_nan=False)
    ]


class ManualSchedule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["manual"] = "manual"


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location_ids: LocationIds
    keywords: Keywords
    platforms: Platforms
    grid: Grid
    schedule: ManualSchedule = Field(default_factory=ManualSchedule)


class ProjectCreate(ProjectConfig):
    company_id: CatalogId
    grid: GridWrite


@with_config(ConfigDict(extra="forbid"))
class ProjectPatch(TypedDict):
    config_version: CatalogId
    location_ids: NotRequired[LocationIds]
    keywords: NotRequired[Keywords]
    platforms: NotRequired[Platforms]
    grid: NotRequired[GridWrite]
    schedule: NotRequired[ManualSchedule]


class ProjectRead(ProjectConfig):
    company_id: CatalogId
    id: UUID
    tenant_id: CatalogId
    config_version: CatalogId
