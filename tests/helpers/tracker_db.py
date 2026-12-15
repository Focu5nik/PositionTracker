import asyncio
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.tracker.src.tracker.core.db import database_url
from apps.tracker.src.tracker.jobs.planning.service import plan_run


def query(schema, sql, params=None):
    _, engine, _ = schema
    with engine.begin() as connection:
        result = connection.execute(text(sql), params or {})
        return result.mappings().all() if result.returns_rows else None


def counts(schema):
    with schema[1].connect() as connection:
        return tuple(
            connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            for table in ("tracking_runs", "location_grids", "geo_points", "check_jobs")
        )


def run_async(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


async def plan(*run_ids):
    engine = create_async_engine(database_url(), hide_parameters=True)

    async def run_one(run_id):
        async with async_sessionmaker(engine)() as session:
            return await plan_run(session, UUID(run_id))

    try:
        return await asyncio.gather(*(run_one(run_id) for run_id in run_ids))
    finally:
        await engine.dispose()


def save_fixture_observations(schema, run_id, count, outcome, rank):
    query(
        schema,
        """
        WITH measured AS (
            UPDATE check_jobs SET status = 'SUCCEEDED' WHERE id IN (
                SELECT id FROM check_jobs WHERE run_id = :run AND status = 'PENDING'
                ORDER BY location_id, keyword_id, row_no, col_no LIMIT :count
            ) RETURNING id
        )
        INSERT INTO position_observations (check_id, outcome, rank, observed_at, source_method)
        SELECT id, :outcome, :rank, now(), 'test' FROM measured
    """,
        dict(run=run_id, count=count, outcome=outcome, rank=rank),
    )
