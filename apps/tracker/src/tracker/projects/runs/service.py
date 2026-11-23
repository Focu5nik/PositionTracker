from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from ...domain.grid import MAX_RADIUS_M, MIN_RADIUS_M
from .. import repository as projects
from ..schemas import Grid, ManualSchedule, Platform
from . import repository
from .models import TrackingRun
from .schemas import RunConfig, RunKeyword, RunLocation, RunRead, RunReceipt


class UnsupportedRunGrid(Exception):
    pass


async def start_run(
    session: AsyncSession,
    tenant_id: int,
    project_id: UUID,
    key: str,
) -> RunReceipt:
    async with session.begin():
        project = await projects.get_project(session, tenant_id, project_id, lock=True)
        existing = await repository.find_by_key(session, project, key)
        if existing is not None:
            return RunReceipt.model_validate(existing)

        config = await projects.get_version(session, project, load_content=False)
        if not MIN_RADIUS_M <= config.radius_m <= MAX_RADIUS_M:
            raise UnsupportedRunGrid
        run = TrackingRun(
            id=uuid4(),
            project_id=project.id,
            idempotency_key=key,
            status="PENDING",
            config_version=config.version,
            scheduled_at=datetime.now(UTC),
        )
        session.add(run)
        return RunReceipt.model_validate(run)


async def read_run(
    session: AsyncSession, tenant_id: int, run_id: UUID
) -> RunRead | None:
    async with session.begin():
        run = await repository.find_run(session, tenant_id, run_id)
        if run is None:
            return None
        config = run.config
        return RunRead(
            run_id=run.id,
            status=run.status,
            project_id=run.project_id,
            config_version=run.config_version,
            config=RunConfig(
                company_id=config.project.company_id,
                keywords=[
                    RunKeyword.model_validate(keyword) for keyword in config.keywords
                ],
                locations=[
                    RunLocation.model_validate(location)
                    for location in config.locations
                ],
                platforms=[Platform(config.platform)],
                grid=Grid(size=config.grid_size, radius_m=config.radius_m),
                schedule=ManualSchedule.model_validate({"mode": config.schedule_mode}),
            ),
            scheduled_at=run.scheduled_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
        )
