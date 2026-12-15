from uuid import UUID, uuid4

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.catalog import CatalogCode
from apps.tracker_contract.projects import ProjectRead

from ..grids.rules import GEOMETRY_VERSION
from . import repository
from .models import ProjectConfigVersion, ProjectKeyword, TrackingProject
from .schemas import Grid, ProjectConfig, ProjectCreate, ProjectPatch


class ProjectAlreadyExists(Exception):
    pass


class ProjectVersionConflict(Exception):
    def __init__(self, current_version: int) -> None:
        self.current_version = current_version


def make_snapshot(
    project: TrackingProject, config: ProjectConfig
) -> ProjectConfigVersion:
    return ProjectConfigVersion(
        id=uuid4(),
        project_id=project.id,
        version_no=project.config_version,
        grid_size=config.grid.size,
        radius_m=config.grid.radius_m,
        geometry_version=GEOMETRY_VERSION,
        keywords=[
            ProjectKeyword(id=uuid4(), text=text) for text in sorted(config.keywords)
        ],
    )


def snapshot_config(snapshot: ProjectConfigVersion) -> ProjectConfig:
    return ProjectConfig(
        keywords=sorted(keyword.text for keyword in snapshot.keywords),
        grid=Grid(size=snapshot.grid_size, radius_m=snapshot.radius_m),
    )


def project_response(project: TrackingProject, config: ProjectConfig) -> ProjectRead:
    return ProjectRead(
        id=project.id,
        tenant_id=project.tenant_id,
        company_id=project.company_id,
        catalog_code=CatalogCode(project.catalog_code),
        config_version=project.config_version,
        keywords=sorted(config.keywords),
        grid=config.grid,
    )


async def create_project(
    session: AsyncSession, tenant_id: int, company_id: int, data: ProjectCreate
) -> ProjectRead:
    async with session.begin():
        project = await session.scalar(
            insert(TrackingProject)
            .values(
                id=uuid4(),
                tenant_id=tenant_id,
                company_id=company_id,
                catalog_code=data.catalog_code,
                config_version=1,
            )
            .on_conflict_do_nothing(constraint="uq_project_catalog")
            .returning(TrackingProject)
        )
        if project is None:
            raise ProjectAlreadyExists
        session.add(make_snapshot(project, data))
        return project_response(project, data)


async def read_project(
    session: AsyncSession, tenant_id: int, company_id: int, project_id: UUID
) -> ProjectRead:
    async with session.begin():
        project = await repository.get_project_with_current_config(
            session, tenant_id, company_id, project_id
        )
        return project_response(project, snapshot_config(project.current_config))


async def list_projects(
    session: AsyncSession, tenant_id: int, company_id: int
) -> list[ProjectRead]:
    async with session.begin():
        projects = await repository.list_projects(session, tenant_id, company_id)
        return [
            project_response(project, snapshot_config(project.current_config))
            for project in projects
        ]


async def update_project(
    session: AsyncSession,
    tenant_id: int,
    company_id: int,
    project_id: UUID,
    patch: ProjectPatch,
) -> ProjectRead:
    async with session.begin():
        project = await repository.lock_project(
            session, tenant_id, company_id, project_id
        )
        if patch["config_version"] != project.config_version:
            raise ProjectVersionConflict(project.config_version)

        current = snapshot_config(await repository.get_version(session, project))
        config = ProjectConfig(
            keywords=sorted(patch.get("keywords", current.keywords)),
            grid=patch.get("grid", current.grid),
        )
        if config != current:
            project.config_version += 1
            session.add(make_snapshot(project, config))
        return project_response(project, config)
