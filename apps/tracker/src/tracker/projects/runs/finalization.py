import logging
import time

from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ...core.db import database_url
from ...jobs.progress import expire_pending_checks, pending_checks, terminal_counts
from .models import TrackingRun

log = logging.getLogger(__name__)


def finalize_one(session: Session) -> bool:
    with session.begin():
        run = session.scalar(
            select(TrackingRun)
            .where(
                TrackingRun.status == "RUNNING",
                or_(
                    TrackingRun.deadline_at <= func.now(),
                    ~pending_checks(TrackingRun.id).exists(),
                ),
            )
            .order_by(TrackingRun.deadline_at, TrackingRun.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            return False

        now = session.execute(select(func.clock_timestamp())).scalar_one()
        if run.deadline_at is not None and now >= run.deadline_at:
            expire_pending_checks(session, run.id)

        succeeded, failed = terminal_counts(session, run.id)
        if not failed:
            run.status = "COMPLETED"
        elif succeeded:
            run.status = "PARTIAL_FAILED"
        else:
            run.status = "FAILED"
        run.finished_at = session.execute(select(func.clock_timestamp())).scalar_one()
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    engine = create_engine(database_url(), pool_pre_ping=True, hide_parameters=True)
    try:
        while True:
            try:
                with Session(engine) as session:
                    for _ in range(50):
                        if not finalize_one(session):
                            break
                    else:
                        continue
            except SQLAlchemyError as exc:
                log.warning("Finalizer poll failed error=%s", type(exc).__name__)
            time.sleep(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
