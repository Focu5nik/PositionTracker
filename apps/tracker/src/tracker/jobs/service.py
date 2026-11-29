from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract import RunStatus

from ..projects.runs import planning
from .models import CheckJob, RequestedJob


@dataclass(frozen=True)
class PlanResult:
    run_id: UUID
    status: RunStatus
    check_count: int


async def count_checks(session: AsyncSession, run_id: UUID) -> int:
    return (
        await session.scalar(
            select(func.count()).select_from(CheckJob).where(CheckJob.run_id == run_id)
        )
    ) or 0


async def check_progress(session: AsyncSession, run_id: UUID) -> tuple[int, int]:
    result = await session.execute(
        select(
            func.count(CheckJob.id),
            func.count(CheckJob.id).filter(CheckJob.status == "SUCCEEDED"),
        ).where(CheckJob.run_id == run_id)
    )
    total, succeeded = result.one()
    return total, succeeded


async def plan_run(session: AsyncSession, run_id: UUID) -> PlanResult:
    async with session.begin():
        run = await planning.lock_run(session, run_id)
        if run.status != "PENDING":
            return PlanResult(
                run_id, cast(RunStatus, run.status), await count_checks(session, run_id)
            )

        inputs = planning.check_inputs_query(run).add_columns(
            func.gen_random_uuid(),
            literal(run.id),
            literal(run.config_id),
            literal("PENDING"),
        )
        statement = (
            insert(CheckJob)
            .from_select(
                [
                    "location_id",
                    "keyword_id",
                    "grid_id",
                    "row_no",
                    "col_no",
                    "id",
                    "run_id",
                    "config_id",
                    "status",
                ],
                inputs,
            )
            .on_conflict_do_nothing(constraint="uq_check_job_logical")
        )
        await session.execute(statement)
        await session.execute(
            insert(RequestedJob)
            .from_select(
                ["check_id", "attempt_no"],
                select(CheckJob.id, CheckJob.attempt_no).where(
                    CheckJob.run_id == run_id, CheckJob.status == "PENDING"
                ),
            )
            .on_conflict_do_nothing(index_elements=["check_id", "attempt_no"])
        )
        count = await count_checks(session, run_id)

        now = datetime.now(UTC)
        run.started_at = now
        if count:
            run.status = "RUNNING"
            result = PlanResult(run_id, "RUNNING", count)
        else:
            run.status = "COMPLETED"
            run.finished_at = now
            result = PlanResult(run_id, "COMPLETED", 0)
        return result
