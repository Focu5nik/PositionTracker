from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from .catalog import CatalogCode
from .runs import RunStatus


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
