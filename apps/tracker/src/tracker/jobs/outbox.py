from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.catalog import CatalogCode

from ..projects.runs.policy import QueueClass
from ..projects.runs.repository import dispatchable_runs
from .models import CheckJob, RequestedJob


@dataclass(frozen=True)
class DeliveryRoute:
    catalog: CatalogCode
    queue_class: QueueClass


@dataclass(frozen=True)
class DeliveryCommand:
    check_id: UUID
    attempt_no: int
    delivery_no: int
    route: DeliveryRoute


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


async def next_commands(
    session: AsyncSession, route: DeliveryRoute, limit: int
) -> list[DeliveryCommand]:
    runs = dispatchable_runs().subquery()
    statement = (
        select(
            RequestedJob.check_id,
            RequestedJob.attempt_no,
            RequestedJob.delivery_no,
        )
        .join(CheckJob, RequestedJob.check_id == CheckJob.id)
        .join(runs, runs.c.id == CheckJob.run_id)
        .where(
            RequestedJob.published_at.is_(None),
            RequestedJob.available_at <= func.now(),
            CheckJob.status == "PENDING",
            CheckJob.attempt_no == RequestedJob.attempt_no,
            runs.c.catalog_code == route.catalog,
            runs.c.queue_class == route.queue_class,
        )
        .order_by(
            RequestedJob.available_at, RequestedJob.check_id, RequestedJob.attempt_no
        )
        .limit(limit)
    )
    return [DeliveryCommand(*row, route) for row in await session.execute(statement)]


async def mark_published(
    session: AsyncSession, commands: list[DeliveryCommand]
) -> None:
    if not commands:
        return
    await session.execute(
        update(RequestedJob)
        .where(
            tuple_(
                RequestedJob.check_id, RequestedJob.attempt_no, RequestedJob.delivery_no
            ).in_(
                [
                    (command.check_id, command.attempt_no, command.delivery_no)
                    for command in commands
                ]
            ),
            RequestedJob.published_at.is_(None),
        )
        .values(published_at=func.now())
    )
