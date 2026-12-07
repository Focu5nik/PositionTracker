from uuid import UUID

from sqlalchemy import Select, SQLColumnExpression, func, select, update
from sqlalchemy.orm import Session

from .models import CheckJob


def check_progress(run_id: SQLColumnExpression[UUID]) -> Select[int, int, int]:
    return select(
        func.count().label("total"),
        func.count().filter(CheckJob.status == "SUCCEEDED").label("succeeded"),
        func.count().filter(CheckJob.status == "FAILED").label("failed"),
    ).where(CheckJob.run_id == run_id)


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
