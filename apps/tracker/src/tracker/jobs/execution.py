from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from ..grids.service import read_point_coordinates
from ..projects.runs.planning import read_run_check_inputs
from .models import CheckJob, PositionObservation
from .provider import ProviderPort, SearchRequest, SearchResult, fixture_top_n
from .ranking import detect_position


class CheckNotFound(Exception):
    pass


class CheckNotExecutable(Exception):
    pass


@dataclass(frozen=True)
class CheckExecution:
    tenant_id: int
    request: SearchRequest
    attempt_no: int


async def execute_check(
    session: AsyncSession, check_id: UUID, provider: ProviderPort
) -> PositionObservation:
    prepared = await session.run_sync(prepare_check, check_id)
    if isinstance(prepared, PositionObservation):
        return prepared
    if prepared is None:
        raise CheckNotExecutable(check_id)
    result = provider.search(prepared.request)
    observation = await session.run_sync(save_observation, check_id, prepared, result)
    if observation is None:
        raise CheckNotExecutable(check_id)
    return observation


def execute_delivery(
    session: Session, check_id: UUID, attempt_no: int, provider: ProviderPort
) -> None:
    prepared = prepare_check(session, check_id, attempt_no=attempt_no)
    if not isinstance(prepared, CheckExecution):
        return
    result = provider.search(prepared.request)
    save_observation(session, check_id, prepared, result)


def prepare_check(
    session: Session, check_id: UUID, *, attempt_no: int | None = None
) -> CheckExecution | PositionObservation | None:
    with session.begin():
        job = session.get(CheckJob, check_id)
        if job is None:
            raise CheckNotFound(check_id)
        if attempt_no is not None and job.attempt_no != attempt_no:
            return None
        if job.status == "SUCCEEDED":
            observation = session.get(PositionObservation, check_id)
            if observation is None:
                raise RuntimeError("Succeeded check requires an observation")
            session.expunge(observation)
            return observation

        if job.status != "PENDING":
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
            top_n=fixture_top_n(),
        )
        return CheckExecution(inputs.tenant_id, request, job.attempt_no)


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
            if job.status != "PENDING":
                return None
            observation = PositionObservation(
                check_id=check_id,
                tenant_id=execution.tenant_id,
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
