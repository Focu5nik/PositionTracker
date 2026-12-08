from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from apps.tracker_contract import RunReceipt, RunStatus

from ..schemas import Grid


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
    grid: Grid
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
