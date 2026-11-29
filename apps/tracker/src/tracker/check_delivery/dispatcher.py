import logging
import time
from collections.abc import Callable
from uuid import UUID

from amqp.exceptions import AMQPError, MessageNacked  # type: ignore[import-untyped]
from kombu.exceptions import KombuError
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..core.db import database_url
from ..jobs.outbox import mark_published, next_command

log = logging.getLogger(__name__)


def dispatch_one(session: Session, publish: Callable[[UUID, int], None]) -> bool:
    with session.begin():
        command = next_command(session)
    if command is None:
        return False
    check_id, attempt_no = command
    publish(check_id, attempt_no)
    with session.begin():
        mark_published(session, check_id, attempt_no)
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
