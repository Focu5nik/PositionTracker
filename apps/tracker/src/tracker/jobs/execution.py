from dataclasses import dataclass
from datetime import timedelta
from random import uniform
from typing import Protocol
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from apps.tracker_contract.catalog import CatalogCode

from ..grids.service import read_point_coordinates
from ..projects.runs import read_run_check_inputs
from ..projects.runs.policy import QueueClass
from ..projects.runs.repository import has_execution_time
from ..providers.contract import (
    PermanentProviderError,
    ProviderNotImplementedError,
    ProviderPort,
    SearchRequest,
    SearchResult,
    TemporaryProviderError,
)
from .models import CheckJob, PositionObservation, RequestedJob
from .ranking import detect_position


class CheckNotFound(Exception):
    pass


@dataclass(frozen=True)
class CheckExecution:
    request: SearchRequest
    attempt_no: int
    delivery_no: int
    queue_class: QueueClass


class StartQuota(Protocol):
    def wait_seconds(self, catalog: CatalogCode, queue_class: QueueClass) -> float: ...

    def pause(self, catalog: CatalogCode, seconds: int) -> None: ...


def execute_check(
    session: Session,
    check_id: UUID,
    attempt_no: int,
    provider: ProviderPort,
    *,
    top_n: int,
    delivery_no: int = 1,
    quota: StartQuota | None = None,
) -> PositionObservation | None:
    prepared = prepare_check(
        session, check_id, attempt_no=attempt_no, delivery_no=delivery_no, top_n=top_n
    )
    if not isinstance(prepared, CheckExecution):
        return prepared
    if quota is not None:
        delay = quota.wait_seconds(prepared.request.catalog_code, prepared.queue_class)
        if delay:
            handle_unsuccessful_check(session, check_id, prepared, delay=delay)
            return None
        with session.begin():
            # The quota check is outside PostgreSQL and the delivery can change while it runs.
            job = session.get(CheckJob, check_id, populate_existing=True)
            if job is None or not current_delivery(
                session, job, attempt_no, delivery_no
            ):
                return None

    try:
        result = provider.search(prepared.request)
    except ProviderNotImplementedError:
        handle_unsuccessful_check(
            session, check_id, prepared, failure_code="PROVIDER_NOT_IMPLEMENTED"
        )
        return None
    except PermanentProviderError as exc:
        handle_unsuccessful_check(session, check_id, prepared, failure_code=exc.code)
        return None
    except TemporaryProviderError as exc:
        if quota is not None and exc.retry_after:
            quota.pause(prepared.request.catalog_code, exc.retry_after)
        handle_unsuccessful_check(
            session, check_id, prepared, retry_after=exc.retry_after
        )
        return None
    return save_observation(session, check_id, prepared, result)


def prepare_check(
    session: Session, check_id: UUID, *, top_n: int, attempt_no: int, delivery_no: int
) -> CheckExecution | PositionObservation | None:
    with session.begin():
        job = session.get(CheckJob, check_id, populate_existing=True)
        if job is None:
            raise CheckNotFound(check_id)
        if job.attempt_no != attempt_no:
            return None
        if job.status == "SUCCEEDED":
            observation = session.get(PositionObservation, check_id)
            if observation is None:
                raise RuntimeError("Succeeded check requires an observation")
            session.expunge(observation)
            return observation

        if not current_delivery(session, job, attempt_no, delivery_no):
            return None

        inputs = read_run_check_inputs(
            session, job.run_id, job.location_id, job.keyword_id
        )
        latitude, longitude = read_point_coordinates(
            session, job.grid_id, job.row_no, job.col_no
        )
        request = SearchRequest(
            catalog_code=inputs.catalog_code,
            location_id=job.location_id,
            keyword=inputs.keyword,
            latitude=latitude,
            longitude=longitude,
            row_no=job.row_no,
            col_no=job.col_no,
            target_place_id=inputs.external_place_id,
            top_n=top_n,
        )
        return CheckExecution(request, attempt_no, delivery_no, inputs.queue_class)


def current_delivery(
    session: Session, job: CheckJob, attempt_no: int, delivery_no: int
) -> bool:
    if job.status != "PENDING" or job.attempt_no != attempt_no:
        return False
    return bool(
        session.scalar(
            select(RequestedJob.check_id).where(
                RequestedJob.check_id == job.id,
                RequestedJob.attempt_no == attempt_no,
                RequestedJob.delivery_no == delivery_no,
                RequestedJob.available_at <= func.clock_timestamp(),
            )
        )
    ) and has_execution_time(session, job.run_id)


def handle_unsuccessful_check(
    session: Session,
    check_id: UUID,
    execution: CheckExecution,
    *,
    delay: float | None = None,
    failure_code: str | None = None,
    retry_after: int = 0,
) -> None:
    with session.begin():
        job = session.get(
            CheckJob, check_id, with_for_update=True, populate_existing=True
        )
        if (
            job is None
            or job.status != "PENDING"
            or job.attempt_no != execution.attempt_no
        ):
            return
        requested = session.get(
            RequestedJob,
            (check_id, execution.attempt_no),
            with_for_update=True,
            populate_existing=True,
        )
        if (
            requested is None
            or requested.delivery_no != execution.delivery_no
            or not has_execution_time(session, job.run_id)
        ):
            return

        now = session.execute(select(func.clock_timestamp())).scalar_one()
        if delay is not None:
            requested.delivery_no += 1
            requested.available_at = now + timedelta(seconds=delay)
            requested.published_at = None
            return

        requested.error_code = failure_code or "TEMPORARY_PROVIDER_ERROR"
        if failure_code is not None or job.attempt_no >= 3:
            job.status = "FAILED"
            job.failure_code = requested.error_code
            return

        delay = max(retry_after, (5, 10)[job.attempt_no - 1]) + uniform(0, 0.5)
        job.attempt_no += 1
        session.add(
            RequestedJob(
                check_id=check_id,
                attempt_no=job.attempt_no,
                available_at=now + timedelta(seconds=delay),
            )
        )


def save_observation(
    session: Session, check_id: UUID, execution: CheckExecution, result: SearchResult
) -> PositionObservation | None:
    position = detect_position(
        result, execution.request.target_place_id, execution.request.top_n
    )
    with session.begin():
        job = session.get(
            CheckJob, check_id, with_for_update=True, populate_existing=True
        )
        if job is None:
            raise CheckNotFound(check_id)
        if job.attempt_no != execution.attempt_no:
            return None
        observation = session.get(PositionObservation, check_id)
        if observation is None:
            if job.status != "PENDING" or not has_execution_time(session, job.run_id):
                return None
            observation = PositionObservation(
                check_id=check_id,
                result_version=1,
                outcome=position.outcome,
                rank=position.rank,
                observed_at=result.observed_at,
                source_method=result.source_method,
            )
            session.add(observation)
            job.status = "SUCCEEDED"
            session.flush()
        session.expunge(observation)
        return observation
