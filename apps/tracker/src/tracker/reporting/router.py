from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.auth import PROJECTS_READ_SCOPE
from apps.tracker_contract.reporting import RunGridReport, RunSummary
from apps.tracker_contract.runs import RUNS_PATH

from ..core.auth import CompanyPrincipal, require_company_scope
from ..core.db import get_db
from .postgres import PostgresReportReader
from .reader import ReportReader

router = APIRouter(
    prefix=RUNS_PATH,
    tags=["reporting"],
    responses={
        401: {"description": "Invalid or missing service token"},
        403: {"description": "Insufficient scope"},
        404: {"description": "Run not found"},
        503: {"description": "Database unavailable"},
    },
)
ReadPrincipal = Annotated[
    CompanyPrincipal, Depends(require_company_scope(PROJECTS_READ_SCOPE))
]


def get_report_reader(
    session: Annotated[AsyncSession, Depends(get_db)],
) -> ReportReader:
    return PostgresReportReader(session)


Reader = Annotated[ReportReader, Depends(get_report_reader)]


@router.get("/{run_id}/summary")
async def read_run_summary(
    run_id: UUID, principal: ReadPrincipal, reader: Reader
) -> RunSummary:
    summary = await reader.get_run_summary(
        principal.tenant_id, principal.company_id, run_id
    )
    if summary is None:
        raise HTTPException(404, "Run not found")
    return summary


@router.get("/{run_id}/grid")
async def read_run_grid(
    run_id: UUID, principal: ReadPrincipal, reader: Reader
) -> RunGridReport:
    grid = await reader.get_grid(principal.tenant_id, principal.company_id, run_id)
    if grid is None:
        raise HTTPException(404, "Run not found")
    return grid
