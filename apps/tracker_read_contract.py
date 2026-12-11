from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from apps.tracker_contract import CatalogCode, ProjectGrid, RunReceipt, RunStatus

RUNS_PATH = "/api/v1/runs"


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


class CompanyRunHistoryItem(RunHistoryItem):
    project_id: UUID
    catalog_code: CatalogCode


class CompanyRunHistoryPage(BaseModel):
    company_id: int
    items: list[CompanyRunHistoryItem]
    next_cursor: str | None


class PositionOutcome(StrEnum):
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    NO_DATA = "NO_DATA"
    AMBIGUOUS = "AMBIGUOUS"


class ReportHeader(BaseModel):
    run_id: UUID
    company_id: int
    catalog_code: CatalogCode
    report_status: RunStatus


class RunSummary(ReportHeader):
    total_checks: int
    succeeded_checks: int
    failed_checks: int
    valid_checks: int
    data_quality_excluded: int
    coverage_pct: float | None
    avg_found_rank: float | None
    top3_pct: float | None
    top10_pct: float | None


class ReportKeyword(BaseModel):
    keyword_id: UUID
    text: str


class GridPoint(BaseModel):
    row_no: int
    col_no: int
    latitude: float
    longitude: float


class GridCell(BaseModel):
    row_no: int
    col_no: int
    state: Literal["PENDING", "FAILED", "MEASURED"]
    outcome: PositionOutcome | None
    rank: int | None


class KeywordResults(BaseModel):
    keyword_id: UUID
    cells: list[GridCell]


class ReportGrid(BaseModel):
    location_id: int
    grid_id: UUID
    grid_size: int
    radius_m: int
    points: list[GridPoint]
    keyword_results: list[KeywordResults]


class RunGridReport(ReportHeader):
    keywords: list[ReportKeyword]
    grids: list[ReportGrid]
    skipped_location_ids: list[int]
