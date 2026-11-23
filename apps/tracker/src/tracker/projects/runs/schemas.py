from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ..schemas import (
    CatalogId,
    Grid,
    Latitude,
    Longitude,
    ManualSchedule,
    Platform,
)


class RunKeyword(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    keyword_id: int = Field(validation_alias="position")
    text: str


class RunLocation(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    location_id: CatalogId
    external_place_id: str
    latitude: Latitude
    longitude: Longitude
    catalog_version: CatalogId


class RunConfig(BaseModel):
    company_id: CatalogId
    keywords: list[RunKeyword]
    locations: list[RunLocation]
    platforms: list[Platform]
    grid: Grid
    schedule: ManualSchedule


class RunReceipt(BaseModel):
    model_config = ConfigDict(from_attributes=True, validate_by_name=True)
    run_id: UUID = Field(validation_alias="id")
    status: Literal["PENDING"]
    config_version: CatalogId


class RunRead(RunReceipt):
    project_id: UUID
    config: RunConfig
    scheduled_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
