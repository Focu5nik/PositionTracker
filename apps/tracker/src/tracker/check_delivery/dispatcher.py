import asyncio
import logging
import signal
import sys
from collections import Counter
from collections.abc import Awaitable, Callable

from aio_pika.exceptions import AMQPError, ChannelInvalidStateError
from redis import RedisError
from redis.asyncio import Redis as AsyncRedis
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apps.tracker_contract.catalog import CatalogCode

from ..core.db import database_url
from ..jobs.outbox import DeliveryCommand, DeliveryRoute, mark_published, next_commands
from ..projects.runs.policy import CatalogCapacity, QueueClass, catalog_capacities
from .publisher import PublishUnconfirmed, connect_publisher
from .quota import dispatcher_redis, pause_remaining

log = logging.getLogger(__name__)

BUFFER_BATCHES = 10
IDLE_DELAY = 0.25
RETRY_DELAY = 1
SHUTDOWN_TIMEOUT = 20
RETRY_ERRORS = (
    AMQPError,
    ChannelInvalidStateError,
    OSError,
    SQLAlchemyError,
    PublishUnconfirmed,
)


async def dispatch_batch(
    sessions: async_sessionmaker[AsyncSession],
    publish: Callable[[DeliveryCommand], Awaitable[None]],
    route: DeliveryRoute,
    limit: int,
) -> bool:
    async with sessions.begin() as session:
        commands = await next_commands(session, route, limit)
    if not commands:
        return False

    results = await asyncio.gather(
        *(publish(command) for command in commands), return_exceptions=True
    )
    confirmed = [
        command
        for command, result in zip(commands, results, strict=True)
        if result is None
    ]
    failures = [result for result in results if isinstance(result, BaseException)]
    if confirmed:
        try:
            async with sessions.begin() as session:
                await mark_published(session, confirmed)
        except SQLAlchemyError as exc:
            failures.insert(0, exc)
    if failures:
        log.warning(
            "Dispatch batch incomplete catalog=%s class=%s attempted=%d confirmed=%d errors=%s",
            route.catalog,
            route.queue_class,
            len(commands),
            len(confirmed),
            dict(Counter(type(error).__name__ for error in failures)),
        )
        raise next(
            (error for error in failures if not isinstance(error, RETRY_ERRORS)),
            failures[0],
        )
    return True


async def wait_or_stop(stopping: asyncio.Event, delay: float) -> None:
    try:
        await asyncio.wait_for(stopping.wait(), timeout=delay)
    except TimeoutError:
        pass


async def dispatch_catalog(
    sessions: async_sessionmaker[AsyncSession],
    catalog: CatalogCode,
    capacity: CatalogCapacity,
    stopping: asyncio.Event,
    redis: AsyncRedis,
) -> None:
    queue_class = QueueClass.SMALL
    while not stopping.is_set():
        route = DeliveryRoute(catalog, queue_class)
        try:
            async with connect_publisher(catalog) as publisher:
                idle_turns = 0
                while not stopping.is_set():
                    try:
                        pause = await pause_remaining(redis, catalog)
                    except RedisError as exc:
                        log.warning(
                            "Pause check failed catalog=%s error=%s",
                            catalog,
                            type(exc).__name__,
                        )
                        pause = RETRY_DELAY
                    if stopping.is_set():
                        break
                    if pause > 0:
                        await wait_or_stop(stopping, pause)
                        continue
                    route = DeliveryRoute(catalog, queue_class)
                    queue_class = (
                        QueueClass.BULK
                        if queue_class == QueueClass.SMALL
                        else QueueClass.SMALL
                    )
                    batch_size = capacity.rate(route.queue_class)
                    ready = await publisher.ready_count(route)
                    if stopping.is_set():
                        break
                    if ready <= batch_size * (
                        BUFFER_BATCHES - 1
                    ) and await dispatch_batch(
                        sessions, publisher.publish, route, batch_size
                    ):
                        idle_turns = 0
                    else:
                        idle_turns += 1
                        if idle_turns == 2:
                            await wait_or_stop(stopping, IDLE_DELAY)
                            idle_turns = 0
        except RETRY_ERRORS as exc:
            log.warning(
                "Dispatch poll failed catalog=%s class=%s error=%s",
                route.catalog,
                route.queue_class,
                type(exc).__name__,
            )
            await wait_or_stop(stopping, RETRY_DELAY)


async def serve() -> None:
    rates = catalog_capacities()
    engine = create_async_engine(
        database_url(), pool_pre_ping=True, hide_parameters=True
    )
    sessions = async_sessionmaker(engine)
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    signals = () if sys.platform == "win32" else (signal.SIGTERM, signal.SIGINT)
    for signum in signals:
        loop.add_signal_handler(signum, stopping.set)
    try:
        async with dispatcher_redis() as redis, asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(
                    dispatch_catalog(sessions, catalog, rate, stopping, redis)
                )
                for catalog, rate in rates.items()
            ]
            await stopping.wait()
            _, pending = await asyncio.wait(tasks, timeout=SHUTDOWN_TIMEOUT)
            for task in pending:
                task.cancel()
    finally:
        for signum in signals:
            loop.remove_signal_handler(signum)
        await engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    asyncio.run(
        serve(),
        loop_factory=asyncio.SelectorEventLoop if sys.platform == "win32" else None,
    )


if __name__ == "__main__":
    main()
