import logging
from functools import lru_cache
from uuid import UUID

from celery.exceptions import Reject, SoftTimeLimitExceeded
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.orm import Session

from ..core.db import database_url
from ..jobs.execution import CheckNotFound, execute_check
from ..providers.router import ProviderRouter
from .celery_app import TASK_NAME, app
from .quota import worker_quota

log = logging.getLogger(__name__)

SEARCH_TOP_N = 12


class CheckExecutionFailed(Exception):
    pass


@lru_cache(maxsize=1)
def worker_engine() -> Engine:
    return create_engine(
        database_url(),
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        hide_parameters=True,
    )


@app.task(name=TASK_NAME)  # type: ignore[untyped-decorator]
def check_position(check_id: str, attempt_no: int, delivery_no: int) -> None:
    if (
        not isinstance(check_id, str)
        or type(attempt_no) is not int
        or attempt_no < 1
        or type(delivery_no) is not int
        or delivery_no < 1
    ):
        log.warning("Ignoring invalid check command")
        return
    try:
        check_uuid = UUID(check_id)
    except ValueError:
        log.warning("Ignoring invalid check command")
        return

    log.info("Processing check check_id=%s attempt_no=%s", check_uuid, attempt_no)
    try:
        with Session(worker_engine()) as session:
            execute_check(
                session,
                check_uuid,
                attempt_no,
                ProviderRouter(),
                top_n=SEARCH_TOP_N,
                delivery_no=delivery_no,
                quota=worker_quota(),
            )
    except CheckNotFound:
        log.warning("Ignoring missing check check_id=%s", check_uuid)
    except SoftTimeLimitExceeded:
        worker_engine().dispose()
        raise Reject("Check timed out", requeue=True) from None
    except DBAPIError as exc:
        if (
            isinstance(exc, (OperationalError, InterfaceError))
            or exc.connection_invalidated
        ):
            raise Reject(
                "Check database temporarily unavailable", requeue=True
            ) from None
        log.error("Check failed check_id=%s error=%s", check_uuid, type(exc).__name__)
        raise CheckExecutionFailed(type(exc).__name__) from None
    except Exception as exc:
        log.error("Check failed check_id=%s error=%s", check_uuid, type(exc).__name__)
        raise CheckExecutionFailed(type(exc).__name__) from None
