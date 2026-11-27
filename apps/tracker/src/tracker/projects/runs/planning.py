from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...grids.models import GeoPoint
from ..models import ProjectKeyword
from .models import RunLocation, TrackingRun


class RunNotFound(Exception):
    pass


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
