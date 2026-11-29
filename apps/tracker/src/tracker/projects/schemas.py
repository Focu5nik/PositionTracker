from typing import Annotated, NotRequired, TypedDict
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    with_config,
)

from apps.tracker_contract import CatalogCode, CatalogId, require_unique

from ..grids.rules import validate_grid_size, validate_radius

MAX_KEYWORDS = 50


def normalize_keyword(value: object) -> object:
    if isinstance(value, str):
        if "\x00" in value:
            raise ValueError("Keyword must not contain a NUL character")
        return " ".join(value.split())
    return value


Keyword = Annotated[
    str, Field(min_length=1, max_length=200), BeforeValidator(normalize_keyword)
]
Keywords = Annotated[
    list[Keyword],
    Field(min_length=1, max_length=MAX_KEYWORDS),
    AfterValidator(require_unique),
]


class Grid(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: Annotated[int, Field(strict=True), AfterValidator(validate_grid_size)]
    radius_m: Annotated[int, BeforeValidator(validate_radius)]


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    keywords: Keywords
    grid: Grid


class ProjectCreate(ProjectConfig):
    company_id: CatalogId
    catalog_code: CatalogCode


@with_config(ConfigDict(extra="forbid"))
class ProjectPatch(TypedDict):
    config_version: CatalogId
    keywords: NotRequired[Keywords]
    grid: NotRequired[Grid]


class ProjectRead(ProjectCreate):
    id: UUID
    tenant_id: CatalogId
    config_version: CatalogId
