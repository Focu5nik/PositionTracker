from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from .models import ProjectConfigVersion, TrackingProject

VERSION_CONTENT = (
    selectinload(ProjectConfigVersion.keywords),
    selectinload(ProjectConfigVersion.locations),
)
CURRENT_CONFIG = joinedload(TrackingProject.current_config, innerjoin=True).options(
    *VERSION_CONTENT
)


class ProjectNotFound(Exception):
    pass


async def get_project(
    session: AsyncSession, tenant_id: int, project_id: UUID, *, lock: bool = False
) -> TrackingProject:
    query = select(TrackingProject).where(
        TrackingProject.tenant_id == tenant_id, TrackingProject.id == project_id
    )
    if lock:
        query = query.with_for_update()
    else:
        query = query.options(CURRENT_CONFIG)
    project = (await session.scalars(query)).one_or_none()
    if project is None:
        raise ProjectNotFound
    return project


async def get_version(
    session: AsyncSession, project: TrackingProject, *, load_content: bool = True
) -> ProjectConfigVersion:
    query = select(ProjectConfigVersion).where(
        ProjectConfigVersion.project_id == project.id,
        ProjectConfigVersion.version == project.config_version,
    )
    if load_content:
        query = query.options(*VERSION_CONTENT)
    return (await session.scalars(query)).one()


async def list_projects(session: AsyncSession, tenant_id: int) -> list[TrackingProject]:
    result = await session.scalars(
        select(TrackingProject)
        .where(TrackingProject.tenant_id == tenant_id)
        .options(CURRENT_CONFIG)
        .order_by(TrackingProject.id)
    )
    return list(result)
