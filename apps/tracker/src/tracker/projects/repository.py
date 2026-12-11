from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload

from .models import ProjectConfigVersion, TrackingProject

CURRENT_CONFIG = joinedload(
    TrackingProject.current_config, innerjoin=True
).selectinload(ProjectConfigVersion.keywords)


class ProjectNotFound(Exception):
    pass


async def get_project_with_current_config(
    session: AsyncSession, tenant_id: int, company_id: int, project_id: UUID
) -> TrackingProject:
    query = (
        select(TrackingProject)
        .where(
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
            TrackingProject.id == project_id,
        )
        .options(CURRENT_CONFIG)
    )
    project = (await session.scalars(query)).one_or_none()
    if project is None:
        raise ProjectNotFound
    return project


async def lock_project(
    session: AsyncSession, tenant_id: int, company_id: int, project_id: UUID
) -> TrackingProject:
    query = (
        select(TrackingProject)
        .where(
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
            TrackingProject.id == project_id,
        )
        .with_for_update()
    )
    project = (await session.scalars(query)).one_or_none()
    if project is None:
        raise ProjectNotFound
    return project


async def lock_company_projects(
    session: AsyncSession, tenant_id: int, company_id: int
) -> list[TrackingProject]:
    return list(
        await session.scalars(
            select(TrackingProject)
            .where(
                TrackingProject.tenant_id == tenant_id,
                TrackingProject.company_id == company_id,
            )
            .order_by(TrackingProject.id)
            .with_for_update()
        )
    )


async def get_version(
    session: AsyncSession, project: TrackingProject, *, load_content: bool = True
) -> ProjectConfigVersion:
    query = select(ProjectConfigVersion).where(
        ProjectConfigVersion.project_id == project.id,
        ProjectConfigVersion.version_no == project.config_version,
    )
    if load_content:
        query = query.options(selectinload(ProjectConfigVersion.keywords))
    return (await session.scalars(query)).one()


async def list_projects(
    session: AsyncSession, tenant_id: int, company_id: int
) -> list[TrackingProject]:
    return list(
        await session.scalars(
            select(TrackingProject)
            .where(
                TrackingProject.tenant_id == tenant_id,
                TrackingProject.company_id == company_id,
            )
            .options(CURRENT_CONFIG)
            .order_by(TrackingProject.id)
        )
    )
