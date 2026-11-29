from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract import RunStatus

from ...projects.runs import planning
from ..models import CheckJob
from ..outbox import enqueue_pending_checks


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


async def plan_run(session: AsyncSession, run_id: UUID) -> PlanResult:
    async with session.begin():
        run = await planning.lock_run(session, run_id)
        if run.status != "PENDING":
            return PlanResult(
                run_id, run.status, await count_checks(session, run_id)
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
        await enqueue_pending_checks(session, run.id)
        count = await count_checks(session, run_id)

        status = await planning.mark_planned(session, run.id, count)
        return PlanResult(run.id, status, count)
