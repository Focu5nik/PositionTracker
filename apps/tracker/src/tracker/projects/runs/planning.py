from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract import CatalogCode

from ...grids.models import GeoPoint
from ..models import ProjectKeyword, TrackingProject
from .models import RunLocation, TrackingRun


class RunNotFound(Exception):
    pass


@dataclass(frozen=True)
class RunCheckInputs:
    tenant_id: int
    catalog_code: CatalogCode
    keyword: str
    external_place_id: str


async def read_run_check_inputs(
    session: AsyncSession, run_id: UUID, location_id: int, keyword_id: UUID
) -> RunCheckInputs:
    result = await session.execute(
        select(
            TrackingProject.tenant_id,
            TrackingProject.catalog_code,
            ProjectKeyword.text,
            RunLocation.external_place_id,
        )
        .select_from(TrackingRun)
        .join(TrackingProject, TrackingProject.id == TrackingRun.project_id)
        .join(RunLocation, RunLocation.run_id == TrackingRun.id)
        .join(ProjectKeyword, ProjectKeyword.config_id == TrackingRun.config_id)
        .where(
            TrackingRun.id == run_id,
            RunLocation.location_id == location_id,
            ProjectKeyword.id == keyword_id,
        )
    )
    tenant_id, catalog, keyword, external_place_id = result.one()
    if external_place_id is None:
        raise RuntimeError("A planned check requires a pinned listing")
    return RunCheckInputs(tenant_id, CatalogCode(catalog), keyword, external_place_id)


async def lock_run(session: AsyncSession, run_id: UUID) -> TrackingRun:
    run = await session.get(TrackingRun, run_id, with_for_update=True)
    if run is None:
        raise RunNotFound
    return run


def check_inputs_query(run: TrackingRun) -> Select[int, UUID, UUID, int, int]:
    return (
        select(
            RunLocation.location_id,
            ProjectKeyword.id.label("keyword_id"),
            GeoPoint.grid_id,
            GeoPoint.row_no,
            GeoPoint.col_no,
        )
        .select_from(RunLocation)
        .join(GeoPoint, GeoPoint.grid_id == RunLocation.grid_id)
        .join(ProjectKeyword, ProjectKeyword.config_id == run.config_id)
        .where(RunLocation.run_id == run.id)
    )
