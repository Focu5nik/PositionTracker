from uuid import UUID

from sqlalchemy import Select, SQLColumnExpression, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from .models import CheckJob


async def check_progress(session: AsyncSession, run_id: UUID) -> tuple[int, int]:
    result = await session.execute(
        select(
            func.count(CheckJob.id),
            func.count(CheckJob.id).filter(CheckJob.status == "SUCCEEDED"),
        ).where(CheckJob.run_id == run_id)
    )
    total, succeeded = result.one()
    return total, succeeded


def pending_checks(run_id: SQLColumnExpression[UUID]) -> Select[UUID]:
    return select(CheckJob.id).where(CheckJob.run_id == run_id, CheckJob.status == "PENDING")


def expire_pending_checks(session: Session, run_id: UUID) -> None:
    session.execute(
        update(CheckJob)
        .where(CheckJob.run_id == run_id, CheckJob.status == "PENDING")
        .values(status="FAILED", failure_code="RUN_DEADLINE_EXCEEDED")
    )


def terminal_counts(session: Session, run_id: UUID) -> tuple[int, int]:
    succeeded, failed = session.execute(
        select(
            func.count().filter(CheckJob.status == "SUCCEEDED"),
            func.count().filter(CheckJob.status == "FAILED"),
        ).where(CheckJob.run_id == run_id)
    ).one()
    return succeeded, failed
