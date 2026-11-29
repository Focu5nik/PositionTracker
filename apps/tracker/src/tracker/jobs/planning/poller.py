import asyncio
import logging
import sys
from datetime import datetime
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ...core.db import database_url
from ...projects.runs.planning import RunNotFound, pending_run_page
from .service import plan_run

log = logging.getLogger(__name__)


async def plan_pending_page(
    sessions: async_sessionmaker[AsyncSession],
    after: tuple[datetime, UUID] | None = None,
    limit: int = 20,
) -> tuple[datetime, UUID] | None:
    async with sessions() as session:
        pending = await pending_run_page(session, after, limit)
    for _, run_id in pending:
        try:
            async with sessions() as session:
                result = await plan_run(session, run_id)
        except (RunNotFound, SQLAlchemyError) as exc:
            log.error("Planning failed run_id=%s error=%s", run_id, type(exc).__name__)
        else:
            log.info(
                "Planned run_id=%s status=%s checks=%s",
                run_id,
                result.status,
                result.check_count,
            )
    return pending[-1] if len(pending) == limit else None


async def serve() -> None:
    engine = create_async_engine(
        database_url(), pool_pre_ping=True, hide_parameters=True
    )
    sessions = async_sessionmaker(engine)
    after = None
    try:
        while True:
            try:
                after = await plan_pending_page(sessions, after)
            except SQLAlchemyError as exc:
                log.error("Planner poll failed error=%s", type(exc).__name__)
                after = None
            if after is None:
                await asyncio.sleep(1)
    finally:
        await engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(
        serve(),
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


if __name__ == "__main__":
    main()
