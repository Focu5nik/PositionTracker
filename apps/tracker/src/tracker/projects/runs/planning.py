from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import Select, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract import RunStatus

from ...grids.models import GeoPoint
from ..models import ProjectKeyword
from .models import RunLocation, TrackingRun


class RunNotFound(Exception):
    pass


@dataclass(frozen=True)
class RunForPlanning:
    id: UUID
    config_id: UUID
    status: RunStatus


async def pending_run_page(
    session: AsyncSession, after: tuple[datetime, UUID] | None, limit: int
) -> list[tuple[datetime, UUID]]:
    statement = (
        select(TrackingRun.accepted_at, TrackingRun.id)
        .where(TrackingRun.status == "PENDING")
        .order_by(TrackingRun.accepted_at, TrackingRun.id)
        .limit(limit)
    )
    if after is not None:
        statement = statement.where(
            tuple_(TrackingRun.accepted_at, TrackingRun.id) > after
        )
    rows = await session.execute(statement)
    return [(accepted_at, run_id) for accepted_at, run_id in rows]


async def lock_run(session: AsyncSession, run_id: UUID) -> RunForPlanning:
    row = (await session.execute(
        select(TrackingRun.id, TrackingRun.config_id, TrackingRun.status)
        .where(TrackingRun.id == run_id)
        .with_for_update()
    )).one_or_none()
    if row is None:
        raise RunNotFound
    return RunForPlanning(row.id, row.config_id, cast(RunStatus, row.status))


async def mark_planned(session: AsyncSession, run_id: UUID, check_count: int) -> RunStatus:
    now = datetime.now(UTC)
    status: RunStatus = "RUNNING" if check_count else "COMPLETED"
    statement = (
        update(TrackingRun)
        .where(TrackingRun.id == run_id)
        .values(status=status, started_at=now)
    )
    if not check_count:
        statement = statement.values(finished_at=now)
    await session.execute(statement)
    return status


def check_inputs_query(run: RunForPlanning) -> Select[int, UUID, UUID, int, int]:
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
