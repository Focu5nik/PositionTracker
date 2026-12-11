from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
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

DEV_ISSUER = "positiontracker-dev"
SIGNING_ALGORITHM = "RS256"
MIN_RSA_KEY_BITS = 2048
TRACKER_AUDIENCE = "positiontracker-tracker"
MONOLITH_SERVICE = "positiontracker-monolith"
INTERNAL_API_PREFIX = "/internal/v1"
INTERNAL_RUNS_PATH = f"{INTERNAL_API_PREFIX}/tracking-runs"
PROJECTS_PATH = "/api/v1/projects"
WHOAMI_SCOPE = "tracker:whoami"
PROJECTS_READ_SCOPE = "tracker:projects:read"
PROJECTS_WRITE_SCOPE = "tracker:projects:write"
RUNS_WRITE_SCOPE = "tracker:runs:write"
MAX_TENANT_ID = 2**63 - 1
IDEMPOTENCY_HEADER = "Idempotency-Key"
IDEMPOTENCY_PATTERN = r"[A-Za-z0-9._~-]+"
MAX_IDEMPOTENCY_LENGTH = 128
CatalogId = Annotated[int, Field(strict=True, gt=0, le=MAX_TENANT_ID)]
RunStatus = Literal["PENDING", "RUNNING", "COMPLETED", "PARTIAL_FAILED", "FAILED"]


class CatalogCode(StrEnum):
    FAKE_MAPS = "fake_maps"
    FAKE_DIRECTORY = "fake_directory"
    FAKE_CATALOG_3 = "fake_catalog_3"


class ProjectGrid(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: int
    radius_m: int


class ProjectRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    tenant_id: CatalogId
    company_id: CatalogId
    catalog_code: CatalogCode
    config_version: CatalogId
    keywords: list[str]
    grid: ProjectGrid


def require_unique[T](values: list[T]) -> list[T]:
    if len(set(values)) != len(values):
        raise ValueError("Items must be unique")
    return values


Catalogs = Annotated[
    list[CatalogCode], Field(min_length=1, max_length=3), AfterValidator(require_unique)
]
LocationIds = Annotated[
    list[CatalogId], Field(min_length=1), AfterValidator(require_unique)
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
    raise ValueError("scheduled_at must be an ISO 8601 datetime with timezone")


class RunCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scheduled_at: Annotated[AwareDatetime, BeforeValidator(validate_timestamp)]
    catalogs: Catalogs
    locations: Annotated[list[RunLocationInput], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_locations(self) -> RunCommand:
        require_unique([location.location_id for location in self.locations])
        catalogs = set(self.catalogs)
        if any(location.listings.keys() - catalogs for location in self.locations):
            raise ValueError("Listings must belong to selected catalogs")
        return self


class ManualRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalogs: Catalogs
    location_ids: LocationIds | None = None

    @model_validator(mode="after")
    def require_non_null_location_ids(self) -> ManualRunRequest:
        if "location_ids" in self.model_fields_set and self.location_ids is None:
            raise ValueError("location_ids must be a nonempty list when provided")
        return self


class RunReceipt(BaseModel):
    run_id: UUID
    catalog_code: CatalogCode
    config_version: CatalogId
    status: RunStatus


class RunBatchReceipt(BaseModel):
    runs: Annotated[list[RunReceipt], Field(min_length=1, max_length=3)]


class Identity(BaseModel):
    service: str
    tenant_id: int
    scopes: list[str]
    database: str
