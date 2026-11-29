from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, contains_eager, joinedload, selectinload

from apps.tracker_contract import CatalogCode

from ..models import ProjectConfigVersion, ProjectKeyword, TrackingProject
from .models import RunLocation, TrackingRun


async def find_by_key(
    session: AsyncSession, tenant_id: int, company_id: int, key: str
) -> list[tuple[TrackingRun, str, int]]:
    result = await session.execute(
        select(
            TrackingRun, TrackingProject.catalog_code, ProjectConfigVersion.version_no
        )
        .join(TrackingRun.config)
        .join(TrackingProject, TrackingProject.id == TrackingRun.project_id)
        .where(
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
            TrackingRun.idempotency_key == key,
        )
        .order_by(TrackingProject.catalog_code)
    )
    return [(run, code, version) for run, code, version in result]


async def find_run(
    session: AsyncSession, tenant_id: int, run_id: UUID
) -> tuple[TrackingRun, int, str] | None:
    result = await session.execute(
        select(TrackingRun, TrackingProject.company_id, TrackingProject.catalog_code)
        .join(TrackingRun.config)
        .join(TrackingProject, TrackingProject.id == TrackingRun.project_id)
        .where(TrackingProject.tenant_id == tenant_id, TrackingRun.id == run_id)
        .options(
            contains_eager(TrackingRun.config).selectinload(
                ProjectConfigVersion.keywords
            ),
            selectinload(TrackingRun.locations).options(joinedload(RunLocation.grid)),
        )
    )
    row = result.one_or_none()
    if row is None:
        return None
    run, company_id, catalog_code = row
    return run, company_id, catalog_code


@dataclass(frozen=True)
class RunCheckInputs:
    tenant_id: int
    catalog_code: CatalogCode
    keyword: str
    external_place_id: str


def read_run_check_inputs(
    session: Session, run_id: UUID, location_id: int, keyword_id: UUID
) -> RunCheckInputs:
    result = session.execute(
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
