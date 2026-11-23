from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from . import repository
from .location_reader import CatalogLocation, MonolithLocationReader
from .models import (
    ProjectConfigVersion,
    ProjectKeyword,
    ProjectLocation,
    TrackingProject,
)
from .schemas import (
    Grid,
    ManualSchedule,
    Platform,
    ProjectConfig,
    ProjectCreate,
    ProjectPatch,
    ProjectRead,
)


class ProjectVersionConflict(Exception):
    def __init__(self, current_version: int) -> None:
        self.current_version = current_version


def make_snapshot(
    version: int, config: ProjectConfig, locations: list[CatalogLocation]
) -> ProjectConfigVersion:
    return ProjectConfigVersion(
        version=version,
        grid_size=config.grid.size,
        radius_m=config.grid.radius_m,
        platform=config.platforms[0].value,
        schedule_mode=config.schedule.mode,
        keywords=[
            ProjectKeyword(text=text, position=position)
            for position, text in enumerate(config.keywords)
        ],
        locations=[
            ProjectLocation(
                location_id=location.location_id,
                position=position,
                external_place_id=location.external_place_id,
                latitude=location.latitude,
                longitude=location.longitude,
                catalog_version=location.version,
            )
            for position, location in enumerate(locations)
        ],
    )


def snapshot_config(snapshot: ProjectConfigVersion) -> ProjectConfig:
    return ProjectConfig(
        location_ids=[location.location_id for location in snapshot.locations],
        keywords=[keyword.text for keyword in snapshot.keywords],
        platforms=[Platform(snapshot.platform)],
        grid=Grid(size=snapshot.grid_size, radius_m=snapshot.radius_m),
        schedule=ManualSchedule.model_validate({"mode": snapshot.schedule_mode}),
    )


def project_response(project: TrackingProject, config: ProjectConfig) -> ProjectRead:
    return ProjectRead(
        id=project.id,
        tenant_id=project.tenant_id,
        company_id=project.company_id,
        config_version=project.config_version,
        location_ids=config.location_ids,
        keywords=config.keywords,
        platforms=config.platforms,
        grid=config.grid,
        schedule=config.schedule,
    )


async def create_project(
    session: AsyncSession,
    reader: MonolithLocationReader,
    tenant_id: int,
    data: ProjectCreate,
) -> ProjectRead:
    locations = reader.resolve(tenant_id, data.company_id, data.location_ids)
    project = TrackingProject(
        id=uuid4(), tenant_id=tenant_id, company_id=data.company_id, config_version=1
    )
    project.versions = [make_snapshot(project.config_version, data, locations)]
    async with session.begin():
        session.add(project)
        return project_response(project, data)


async def read_project(
    session: AsyncSession, tenant_id: int, project_id: UUID
) -> ProjectRead:
    async with session.begin():
        project = await repository.get_project(session, tenant_id, project_id)
        return project_response(project, snapshot_config(project.current_config))


async def list_projects(session: AsyncSession, tenant_id: int) -> list[ProjectRead]:
    async with session.begin():
        projects = await repository.list_projects(session, tenant_id)
        return [
            project_response(project, snapshot_config(project.current_config))
            for project in projects
        ]


async def update_project(
    session: AsyncSession,
    reader: MonolithLocationReader,
    tenant_id: int,
    project_id: UUID,
    patch: ProjectPatch,
) -> ProjectRead:
    async with session.begin():
        project = await repository.get_project(
            session, tenant_id, project_id, lock=True
        )
        if patch["config_version"] != project.config_version:
            raise ProjectVersionConflict(project.config_version)

        snapshot = await repository.get_version(session, project)
        current = snapshot_config(snapshot)
        grid = patch.get("grid", current.grid)
        config = ProjectConfig(
            location_ids=patch.get("location_ids", current.location_ids),
            keywords=patch.get("keywords", current.keywords),
            platforms=patch.get("platforms", current.platforms),
            grid=Grid(size=grid.size, radius_m=grid.radius_m),
            schedule=patch.get("schedule", current.schedule),
        )
        if config != current:
            if config.location_ids != current.location_ids:
                locations = reader.resolve(
                    tenant_id, project.company_id, config.location_ids
                )
            else:
                locations = [
                    CatalogLocation(
                        location_id=location.location_id,
                        latitude=location.latitude,
                        longitude=location.longitude,
                        external_place_id=location.external_place_id,
                        version=location.catalog_version,
                    )
                    for location in snapshot.locations
                ]
            project.config_version += 1
            new_snapshot = make_snapshot(project.config_version, config, locations)
            new_snapshot.project = project
            session.add(new_snapshot)
        return project_response(project, config)
