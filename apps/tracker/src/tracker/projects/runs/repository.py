from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager

from ..models import ProjectConfigVersion, TrackingProject
from ..repository import VERSION_CONTENT
from .models import TrackingRun


async def find_by_key(
    session: AsyncSession, project: TrackingProject, key: str
) -> TrackingRun | None:
    return (
        await session.scalars(
            select(TrackingRun).where(
                TrackingRun.project_id == project.id,
                TrackingRun.idempotency_key == key,
            )
        )
    ).one_or_none()


async def find_run(
    session: AsyncSession, tenant_id: int, run_id: UUID
) -> TrackingRun | None:
    return (
        await session.scalars(
            select(TrackingRun)
            .join(TrackingRun.config)
            .join(ProjectConfigVersion.project)
            .where(TrackingProject.tenant_id == tenant_id, TrackingRun.id == run_id)
            .options(
                contains_eager(TrackingRun.config).options(
                    contains_eager(ProjectConfigVersion.project), *VERSION_CONTENT
                )
            )
        )
    ).one_or_none()
