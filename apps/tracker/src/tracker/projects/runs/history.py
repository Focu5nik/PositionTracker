from base64 import b64decode, urlsafe_b64encode
from datetime import datetime
from uuid import UUID

from sqlalchemy import Select, func, select, true, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.projects import ProjectGrid
from apps.tracker_contract.runs import (
    CompanyHistoryQuery,
    CompanyRunHistoryItem,
    CompanyRunHistoryPage,
    RunHistoryItem,
    RunHistoryPage,
    RunSettings,
)

from ..models import ProjectConfigVersion, ProjectKeyword, TrackingProject
from .models import TrackingRun

type HistoryPosition = tuple[datetime, UUID]


def encode_cursor(item: RunHistoryItem) -> str:
    position = f"{item.accepted_at.isoformat()}/{item.run_id}"
    return urlsafe_b64encode(position.encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> HistoryPosition:
    try:
        data = b64decode(
            cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
        )
        timestamp, run_id = data.decode("ascii").split("/", 1)
        accepted_at = datetime.fromisoformat(timestamp)
        if accepted_at.utcoffset() is None:
            raise ValueError
        return accepted_at, UUID(run_id)
    except ValueError:
        raise ValueError("Invalid run history cursor") from None


def project_run_page(
    limit: int, before: HistoryPosition | None
) -> Select[UUID, datetime, str, UUID]:
    page = (
        select(
            TrackingRun.id.label("run_id"),
            TrackingRun.accepted_at,
            TrackingRun.status,
            TrackingRun.config_id,
        )
        .where(TrackingRun.project_id == TrackingProject.id)
        .order_by(TrackingRun.accepted_at.desc(), TrackingRun.id.desc())
        .limit(limit + 1)
        .correlate(TrackingProject)
    )
    if before is not None:
        page = page.where(tuple_(TrackingRun.accepted_at, TrackingRun.id) < before)
    return page


async def list_runs(
    session: AsyncSession,
    tenant_id: int,
    company_id: int,
    project_id: UUID,
    limit: int,
    before: HistoryPosition | None,
) -> RunHistoryPage | None:
    runs = project_run_page(limit, before).lateral("run_history")
    result = await session.execute(
        select(
            TrackingProject.company_id, runs.c.run_id, runs.c.accepted_at, runs.c.status
        )
        .select_from(TrackingProject)
        .outerjoin(runs, true())
        .where(
            TrackingProject.id == project_id,
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
        )
        .order_by(runs.c.accepted_at.desc(), runs.c.run_id.desc())
    )
    rows = result.mappings().all()
    if not rows:
        return None
    items = [
        RunHistoryItem.model_validate(row)
        for row in rows[:limit]
        if row.run_id is not None
    ]
    return RunHistoryPage(
        project_id=project_id,
        company_id=rows[0].company_id,
        items=items,
        next_cursor=encode_cursor(items[-1]) if len(rows) > limit else None,
    )


async def list_company_runs(
    session: AsyncSession,
    tenant_id: int,
    company_id: int,
    query: CompanyHistoryQuery,
    before: HistoryPosition | None,
) -> CompanyRunHistoryPage:
    limit = query.limit
    page = project_run_page(limit, before)
    if query.status is not None:
        page = page.where(TrackingRun.status == query.status)
    if query.accepted_from is not None:
        page = page.where(TrackingRun.accepted_at >= query.accepted_from)
    if query.accepted_before is not None:
        page = page.where(TrackingRun.accepted_at < query.accepted_before)
    runs = page.lateral("run_history")
    catalogs = (
        TrackingProject.catalog_code == query.catalog_code
        if query.catalog_code is not None
        else true()
    )
    keywords = (
        select(func.array_agg(ProjectKeyword.text))
        .where(ProjectKeyword.config_id == ProjectConfigVersion.id)
        .correlate(ProjectConfigVersion)
        .scalar_subquery()
    )
    result = await session.execute(
        select(
            TrackingProject.id.label("project_id"),
            TrackingProject.catalog_code,
            runs.c.run_id,
            runs.c.accepted_at,
            runs.c.status,
            ProjectConfigVersion.grid_size,
            ProjectConfigVersion.radius_m,
            keywords.label("keywords"),
        )
        .select_from(TrackingProject)
        .join(runs, true())
        .join(ProjectConfigVersion, ProjectConfigVersion.id == runs.c.config_id)
        .where(
            catalogs,
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
        )
        .order_by(runs.c.accepted_at.desc(), runs.c.run_id.desc())
        .limit(limit + 1)
    )
    rows = result.mappings().all()
    items = [
        CompanyRunHistoryItem.model_validate(
            dict(
                row,
                settings=RunSettings(
                    grid=ProjectGrid(size=row.grid_size, radius_m=row.radius_m),
                    keywords=sorted(row.keywords or []),
                ),
            )
        )
        for row in rows[:limit]
    ]
    return CompanyRunHistoryPage(
        company_id=company_id,
        items=items,
        next_cursor=encode_cursor(items[-1]) if len(rows) > limit else None,
    )
