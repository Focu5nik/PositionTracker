from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from ..grids.service import read_point_coordinates
from ..projects.runs.planning import read_run_check_inputs
from .models import CheckJob, PositionObservation
from .provider import ProviderPort, SearchRequest, fixture_top_n
from .ranking import detect_position


class CheckNotFound(Exception):
    pass


async def execute_check(
    session: AsyncSession, check_id: UUID, provider: ProviderPort
) -> PositionObservation:
    async with session.begin():
        observation = await session.get(PositionObservation, check_id)
        if observation is not None:
            session.expunge(observation)
            return observation

        job = await session.get(CheckJob, check_id)
        if job is None:
            raise CheckNotFound(check_id)

        inputs = await read_run_check_inputs(
            session, job.run_id, job.location_id, job.keyword_id
        )
        latitude, longitude = await read_point_coordinates(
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

    result = provider.search(request)
    position = detect_position(result, request.target_place_id, request.top_n)

    async with session.begin():
        job = await session.get(CheckJob, check_id, with_for_update=True, populate_existing=True)
        if job is None:
            raise CheckNotFound(check_id)
        observation = await session.get(PositionObservation, check_id)
        if observation is None:
            observation = PositionObservation(
                check_id=check_id,
                tenant_id=inputs.tenant_id,
                result_version=1,
                outcome=position.outcome,
                rank=position.rank,
                observed_at=result.observed_at,
                source_method=result.source_method,
            )
            session.add(observation)
            job.status = "SUCCEEDED"
            await session.flush()
        session.expunge(observation)
        return observation
