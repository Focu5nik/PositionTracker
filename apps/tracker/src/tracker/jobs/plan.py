import argparse
import asyncio
import sys
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ..core.db import database_url
from ..projects.runs.planning import RunNotFound
from .service import PlanResult, plan_run


async def run_once(run_id: UUID) -> PlanResult:
    engine = create_async_engine(database_url(), hide_parameters=True)
    try:
        async with async_sessionmaker(engine)() as session:
            return await plan_run(session, run_id)
    finally:
        await engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Plan checks for one accepted Tracker run."
    )
    parser.add_argument("--run-id", type=UUID, required=True)
    args = parser.parse_args()
    try:
        result = asyncio.run(
            run_once(args.run_id),
            loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
        )
    except RunNotFound:
        print("Run not found.", file=sys.stderr)
        return 1
    except SQLAlchemyError, KeyError:
        print(
            "Unable to plan the run. Check the Tracker database configuration.",
            file=sys.stderr,
        )
        return 1
    print(f"{result.run_id} {result.status} checks={result.check_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
