from datetime import UTC, datetime
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.catalog import CatalogCode
from apps.tracker_contract.runs import (
    RunBatchReceipt,
    RunCommand,
    RunConfig,
    RunKeyword,
    RunLocationRead,
    RunRead,
    RunReceipt,
    RunStatus,
)

from ...grids.service import GridKey, ensure_grid
from .. import repository as projects
from ..models import ProjectConfigVersion
from ..schemas import Grid
from . import repository
from .models import RunLocation, TrackingRun


class RunKeyConflict(Exception):
    pass


def receipt(run: TrackingRun, catalog: str, version: int) -> RunReceipt:
    return RunReceipt(
        run_id=run.id,
        catalog_code=CatalogCode(catalog),
        config_version=version,
        status=cast(RunStatus, run.status),
    )


async def accept_runs(
    session: AsyncSession,
    tenant_id: int,
    company_id: int,
    command: RunCommand,
    key: str,
) -> RunBatchReceipt:
    catalogs = sorted(command.catalogs)
    async with session.begin():
        locked = await projects.lock_company_projects(session, tenant_id, company_id)
        existing = await repository.find_by_key(session, tenant_id, company_id, key)
        if existing:
            if [catalog for _, catalog, _ in existing] != catalogs:
                raise RunKeyConflict
            return RunBatchReceipt(
                runs=[receipt(run, code, version) for run, code, version in existing]
            )

        by_catalog = {project.catalog_code: project for project in locked}
        if any(code not in by_catalog for code in catalogs):
            raise projects.ProjectNotFound
        configs = {
            code: await projects.get_version(
                session, by_catalog[code], load_content=False
            )
            for code in catalogs
        }
        bindings = grid_bindings(tenant_id, company_id, command, configs)
        # A common lock order also applies when the same grids appear under different catalogs.
        grid_ids = {
            grid: await ensure_grid(session, grid)
            for grid in sorted(set(bindings.values()))
        }
        accepted_at = datetime.now(UTC)
        runs = []
        for code, config in configs.items():
            run = TrackingRun(
                id=uuid4(),
                project_id=config.project_id,
                config_id=config.id,
                idempotency_key=key,
                status="PENDING",
                scheduled_at=command.scheduled_at,
                accepted_at=accepted_at,
            )
            run.locations = []
            for location in command.locations:
                grid = bindings.get((code, location.location_id))
                run.locations.append(
                    RunLocation(
                        location_id=location.location_id,
                        grid_id=grid_ids[grid] if grid is not None else None,
                        external_place_id=location.listings.get(code),
                    )
                )
            session.add(run)
            runs.append(receipt(run, code, config.version_no))
        return RunBatchReceipt(runs=runs)


def grid_bindings(
    tenant_id: int,
    company_id: int,
    command: RunCommand,
    configs: dict[CatalogCode, ProjectConfigVersion],
) -> dict[tuple[CatalogCode, int], GridKey]:
    # The full owner tuple is part of every lookup and insert.
    return {
        (code, location.location_id): GridKey(
            tenant_id,
            company_id,
            location.location_id,
            int(Decimal(location.latitude) * 1_000_000),
            int(Decimal(location.longitude) * 1_000_000),
            config.radius_m,
            config.grid_size,
            config.geometry_version,
        )
        for location in command.locations
        for code, config in configs.items()
        if code in location.listings
    }


async def read_run(
    session: AsyncSession, tenant_id: int, company_id: int, run_id: UUID
) -> RunRead | None:
    async with session.begin():
        found = await repository.find_run(session, tenant_id, company_id, run_id)
        if found is None:
            return None
        run, catalog_code, total, succeeded, failed = found
        config = run.config
        terminal = succeeded + failed
        pending = total - terminal
        if total:
            progress_pct = 100 * terminal / total
        else:
            progress_pct = 100.0 if run.status == "COMPLETED" else 0.0
        return RunRead(
            **receipt(run, catalog_code, config.version_no).model_dump(),
            project_id=run.project_id,
            config=RunConfig(
                company_id=company_id,
                keywords=[
                    RunKeyword(keyword_id=keyword.id, text=keyword.text)
                    for keyword in sorted(
                        config.keywords, key=lambda keyword: keyword.text
                    )
                ],
                locations=[
                    RunLocationRead.model_validate(location)
                    for location in run.locations
                ],
                grid=Grid(size=config.grid_size, radius_m=config.radius_m),
                geometry_version=config.geometry_version,
            ),
            scheduled_at=run.scheduled_at,
            accepted_at=run.accepted_at,
            started_at=run.started_at,
            finished_at=run.finished_at,
            deadline_at=run.deadline_at,
            check_count=total,
            succeeded_check_count=succeeded,
            failed_check_count=failed,
            pending_check_count=pending,
            progress_pct=progress_pct,
            skipped_location_ids=[
                location.location_id
                for location in run.locations
                if location.grid_id is None
            ],
        )
