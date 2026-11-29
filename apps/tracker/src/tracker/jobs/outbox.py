from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from .models import CheckJob, RequestedJob


async def enqueue_pending_checks(session: AsyncSession, run_id: UUID) -> None:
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


def next_command(session: Session) -> tuple[UUID, int] | None:
    command = session.execute(
        select(RequestedJob.check_id, RequestedJob.attempt_no)
        .join(CheckJob, RequestedJob.check_id == CheckJob.id)
        .where(
            RequestedJob.published_at.is_(None),
            RequestedJob.available_at <= func.now(),
            CheckJob.status == "PENDING",
            CheckJob.attempt_no == RequestedJob.attempt_no,
        )
        .order_by(RequestedJob.available_at, RequestedJob.check_id, RequestedJob.attempt_no)
        .limit(1)
    ).one_or_none()
    if command is None:
        return None
    return command.check_id, command.attempt_no


def mark_published(session: Session, check_id: UUID, attempt_no: int) -> None:
    session.execute(
        update(RequestedJob)
        .where(
            RequestedJob.check_id == check_id,
            RequestedJob.attempt_no == attempt_no,
            RequestedJob.published_at.is_(None),
        )
        .values(published_at=func.now())
    )
