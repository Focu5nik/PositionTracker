from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session, contains_eager, joinedload, selectinload

from apps.tracker_contract.catalog import CatalogCode

from ...jobs.progress import check_progress
from ..models import ProjectConfigVersion, ProjectKeyword, TrackingProject
from .models import RunLocation, TrackingRun
from .policy import QueueClass


def dispatchable_runs() -> Select[UUID, str, str | None]:
    return (
        select(TrackingRun.id, TrackingProject.catalog_code, TrackingRun.queue_class)
        .join(TrackingProject, TrackingProject.id == TrackingRun.project_id)
        .where(
            TrackingRun.status == "RUNNING",
            TrackingRun.deadline_at > func.clock_timestamp(),
        )
    )


def has_execution_time(session: Session, run_id: UUID) -> bool:
    return bool(
        session.scalar(
            select(TrackingRun.deadline_at > func.clock_timestamp()).where(
                TrackingRun.id == run_id, TrackingRun.status == "RUNNING"
            )
        )
    )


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
    session: AsyncSession, tenant_id: int, company_id: int, run_id: UUID
) -> tuple[TrackingRun, str, int, int, int] | None:
    progress = check_progress(TrackingRun.id).lateral("check_progress")
    result = await session.execute(
        select(
            TrackingRun,
            TrackingProject.catalog_code,
            progress.c.total,
            progress.c.succeeded,
            progress.c.failed,
        )
        .select_from(TrackingRun)
        .join(TrackingRun.config)
        .join(TrackingProject, TrackingProject.id == TrackingRun.project_id)
        .join(progress, true())
        .where(
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
            TrackingRun.id == run_id,
        )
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
    run, catalog_code, total, succeeded, failed = row
    return run, catalog_code, total, succeeded, failed


@dataclass(frozen=True)
class RunCheckInputs:
    catalog_code: CatalogCode
    keyword: str
    external_place_id: str
    queue_class: QueueClass


def read_run_check_inputs(
    session: Session, run_id: UUID, location_id: int, keyword_id: UUID
) -> RunCheckInputs:
    result = session.execute(
        select(
            TrackingProject.catalog_code,
            ProjectKeyword.text,
            RunLocation.external_place_id,
            TrackingRun.queue_class,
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
    catalog, keyword, external_place_id, queue_class = result.one()
    if external_place_id is None or queue_class is None:
        raise RuntimeError(
            "A planned check requires a pinned listing and a run execution policy"
        )
    return RunCheckInputs(
        CatalogCode(catalog), keyword, external_place_id, QueueClass(queue_class)
    )
