import logging
import time
from collections.abc import Callable
from uuid import UUID

from amqp.exceptions import AMQPError, MessageNacked  # type: ignore[import-untyped]
from kombu.exceptions import KombuError
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..core.db import database_url
from .models import CheckJob, RequestedJob

log = logging.getLogger(__name__)


def dispatch_one(session: Session, publish: Callable[[UUID, int], None]) -> bool:
    with session.begin():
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
        return False
    check_id, attempt_no = command
    publish(check_id, attempt_no)
    with session.begin():
        session.execute(
            update(RequestedJob)
            .where(
                RequestedJob.check_id == check_id,
                RequestedJob.attempt_no == attempt_no,
                RequestedJob.published_at.is_(None),
            )
            .values(published_at=func.now())
        )
    return True


def main() -> None:
    from .celery_app import CheckPublisher, PublishReturned, app

    logging.basicConfig(level=logging.INFO)
    engine = create_engine(database_url(), pool_pre_ping=True, hide_parameters=True)
    try:
        while True:
            try:
                with (
                    app.connection_for_write(
                        transport_options={"read_timeout": 5, "write_timeout": 5}
                    ) as connection,
                    Session(engine) as session,
                ):
                    publish = CheckPublisher(connection)
                    for _ in range(50):
                        if not dispatch_one(session, publish):
                            break
                    else:
                        continue
            except (
                AMQPError,
                MessageNacked,
                KombuError,
                OSError,
                PublishReturned,
                SQLAlchemyError,
            ) as exc:
                log.warning("Dispatch poll failed error=%s", type(exc).__name__)
            time.sleep(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
