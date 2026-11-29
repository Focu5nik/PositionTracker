from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from ..grids.service import read_point_coordinates
from ..projects.runs import read_run_check_inputs
from ..providers.contract import ProviderPort, SearchRequest, SearchResult
from .models import CheckJob, PositionObservation
from .ranking import detect_position


class CheckNotFound(Exception):
    pass


@dataclass(frozen=True)
class CheckExecution:
    tenant_id: int
    request: SearchRequest
    attempt_no: int


def execute_check(
    session: Session,
    check_id: UUID,
    attempt_no: int,
    provider: ProviderPort,
    *,
    top_n: int,
) -> PositionObservation | None:
    prepared = prepare_check(session, check_id, attempt_no=attempt_no, top_n=top_n)
    if not isinstance(prepared, CheckExecution):
        return prepared
    result = provider.search(prepared.request)
    return save_observation(session, check_id, prepared, result)


def prepare_check(
    session: Session, check_id: UUID, *, top_n: int, attempt_no: int
) -> CheckExecution | PositionObservation | None:
    with session.begin():
        job = session.get(CheckJob, check_id)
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
            top_n=top_n,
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
