from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from .auth import INTERNAL_API_PREFIX
from .catalog import CatalogCode, CatalogId
from .projects import ProjectGrid
from .validation import require_unique

INTERNAL_RUNS_PATH = f"{INTERNAL_API_PREFIX}/tracking-runs"
RUNS_PATH = "/api/v1/runs"
IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_PATTERN = r"[A-Za-z0-9._~-]+"
MAX_IDEMPOTENCY_LENGTH = 128
RunStatus = Literal["PENDING", "RUNNING", "COMPLETED", "PARTIAL_FAILED", "FAILED"]


Catalogs = Annotated[
    list[CatalogCode], Field(min_length=1, max_length=3), AfterValidator(require_unique)
]

PlaceId = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=255,
        pattern=r"^[^\x00]*[^\s\x00][^\x00]*$",
    ),
]


def coordinate(value: str, limit: int) -> str:
    if not -limit <= Decimal(value) <= limit:
        raise ValueError(f"Coordinate must be between {-limit} and {limit}")
    return value


Coordinate = Annotated[
    str, StringConstraints(strict=True, pattern=r"^[+-]?[0-9]{1,3}(\.[0-9]{1,6})?$")
]
Latitude = Annotated[Coordinate, AfterValidator(lambda value: coordinate(value, 90))]
Longitude = Annotated[Coordinate, AfterValidator(lambda value: coordinate(value, 180))]


class RunLocationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    location_id: CatalogId
    latitude: Latitude
    longitude: Longitude
    listings: dict[CatalogCode, PlaceId]


def validate_timestamp(value: object) -> object:
    if isinstance(value, datetime) or (isinstance(value, str) and "T" in value):
        return value
    raise ValueError("Expected an ISO 8601 datetime with timezone")


Timestamp = Annotated[AwareDatetime, BeforeValidator(validate_timestamp)]


class RunCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scheduled_at: Timestamp
    catalogs: Catalogs
    locations: Annotated[list[RunLocationInput], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_locations(self) -> RunCommand:
        require_unique([location.location_id for location in self.locations])
        catalogs = set(self.catalogs)
        if any(location.listings.keys() - catalogs for location in self.locations):
            raise ValueError("Listings must belong to selected catalogs")
        return self


class RunReceipt(BaseModel):
    run_id: UUID
    catalog_code: CatalogCode
    config_version: CatalogId
    status: RunStatus


class RunBatchReceipt(BaseModel):
    runs: Annotated[list[RunReceipt], Field(min_length=1, max_length=3)]


class RunKeyword(BaseModel):
    keyword_id: UUID
    text: str


class PinnedGrid(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    center_lat_e6: int
    center_lon_e6: int
    grid_size: int
    radius_m: int
    geometry_version: int


class RunLocationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    location_id: int
    external_place_id: str | None
    grid: PinnedGrid | None


class RunConfig(BaseModel):
    company_id: int
    keywords: list[RunKeyword]
    locations: list[RunLocationRead]
    grid: ProjectGrid
    geometry_version: int


class RunRead(RunReceipt):
    project_id: UUID
    config: RunConfig
    scheduled_at: datetime
    accepted_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    deadline_at: datetime | None
    check_count: int
    succeeded_check_count: int
    failed_check_count: int
    pending_check_count: int
    progress_pct: float
    skipped_location_ids: list[int]


class RunHistoryItem(BaseModel):
    run_id: UUID
    accepted_at: datetime
    status: RunStatus


class RunHistoryPage(BaseModel):
    project_id: UUID
    company_id: int
    items: list[RunHistoryItem]
    next_cursor: str | None


class CompanyHistoryQuery(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(
        default=None, min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_-]+$"
    )
    catalog_code: CatalogCode | None = None
    status: RunStatus | None = None
    accepted_from: Timestamp | None = None
    accepted_before: Timestamp | None = None

    @model_validator(mode="after")
    def validate_period(self) -> CompanyHistoryQuery:
        if (
            self.accepted_from is not None
            and self.accepted_before is not None
            and self.accepted_from >= self.accepted_before
        ):
            raise ValueError("accepted_from must precede accepted_before")
        return self


class RunSettings(BaseModel):
    grid: ProjectGrid
    keywords: list[str]


class CompanyRunHistoryItem(RunHistoryItem):
    project_id: UUID
    catalog_code: CatalogCode
    settings: RunSettings | None = None


class CompanyRunHistoryPage(BaseModel):
    company_id: int
    items: list[CompanyRunHistoryItem]
    next_cursor: str | None
