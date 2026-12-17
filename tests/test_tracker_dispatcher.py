import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from redis import RedisError

from apps.tracker.src.tracker.check_delivery import dispatcher
from apps.tracker.src.tracker.projects.runs.policy import CatalogCapacity, QueueClass
from apps.tracker_contract.catalog import CatalogCode

from .helpers.tracker_db import run_async

pytestmark = pytest.mark.fast

SMALL, BULK = QueueClass.SMALL, QueueClass.BULK
CAPACITY = CatalogCapacity(small=3, bulk=2)


@pytest.fixture
def redis():
    return SimpleNamespace(pttl=AsyncMock(return_value=-2))


def test_catalog_waits_through_extension_and_redis_outage_before_refill(
    monkeypatch, redis
):
    async def drive():
        stopping = asyncio.Event()
        waits = []
        redis.pttl.side_effect = [1200, 4000, RedisError(), 0]

        async def wait(_stopping, delay):
            waits.append(delay)

        async def ready_count(route):
            assert waits == [1.2, 4, dispatcher.RETRY_DELAY]
            assert route.queue_class == SMALL
            return 0

        @asynccontextmanager
        async def connect(_catalog):
            yield SimpleNamespace(ready_count=ready_count, publish=None)

        async def dispatch(_sessions, _publish, route, limit):
            assert route.queue_class == SMALL
            stopping.set()
            return True

        monkeypatch.setattr(dispatcher, "connect_publisher", connect)
        monkeypatch.setattr(dispatcher, "wait_or_stop", wait)
        monkeypatch.setattr(dispatcher, "dispatch_batch", dispatch)
        await dispatcher.dispatch_catalog(
            None, CatalogCode.FAKE_MAPS, CAPACITY, stopping, redis
        )
        assert redis.pttl.await_count == 4

    run_async(drive())


def test_paused_catalog_does_not_block_others_or_shutdown(monkeypatch, redis):
    async def drive():
        stopping = asyncio.Event()
        paused = asyncio.Event()

        async def pttl(key):
            if "{yandex_maps}" in key:
                paused.set()
                return 60_000
            await paused.wait()
            return -2

        async def ready_count(route):
            assert route.catalog == CatalogCode.FAKE_MAPS
            stopping.set()
            return 0

        @asynccontextmanager
        async def connect(_catalog):
            yield SimpleNamespace(ready_count=ready_count, publish=None)

        redis.pttl.side_effect = pttl
        monkeypatch.setattr(dispatcher, "connect_publisher", connect)
        await asyncio.wait_for(
            asyncio.gather(
                *(
                    dispatcher.dispatch_catalog(
                        None, catalog, CAPACITY, stopping, redis
                    )
                    for catalog in (CatalogCode.YANDEX_MAPS, CatalogCode.FAKE_MAPS)
                )
            ),
            timeout=2,
        )
        assert redis.pttl.await_count == 2

    run_async(drive())


@pytest.mark.parametrize(
    ("depths", "active", "expected"),
    [
        ([27, 18, 28, 19], {SMALL, BULK}, [(SMALL, 3), (BULK, 2)]),
        ([0, 0, 3, 0, 6, 0], {SMALL}, [(SMALL, 3), (BULK, 2)] * 3),
    ],
)
def test_catalog_alternates_and_only_refills_when_a_batch_fits(
    monkeypatch, depths, active, expected, redis
):
    turns, batches, waits = [], [], []

    async def drive():
        stopping = asyncio.Event()
        counts = iter(depths)

        async def ready_count(route):
            turns.append(route.queue_class)
            return next(counts)

        @asynccontextmanager
        async def connect(_catalog):
            yield SimpleNamespace(ready_count=ready_count, publish=None)

        async def dispatch(_sessions, _publish, route, limit):
            batches.append((route.queue_class, limit))
            if len(turns) == len(depths):
                stopping.set()
            return route.queue_class in active

        async def wait(_stopping, delay):
            waits.append(delay)
            stopping.set()

        monkeypatch.setattr(dispatcher, "connect_publisher", connect)
        monkeypatch.setattr(dispatcher, "dispatch_batch", dispatch)
        monkeypatch.setattr(dispatcher, "wait_or_stop", wait)
        await dispatcher.dispatch_catalog(
            None, CatalogCode.FAKE_MAPS, CAPACITY, stopping, redis
        )

    run_async(drive())
    assert turns == [SMALL, BULK] * (len(depths) // 2)
    assert batches == expected
    assert waits == ([0.25] if SMALL in active and BULK in active else [])


def test_catalogs_keep_dispatching_and_finish_inflight_batches_on_stop(
    monkeypatch, redis
):
    async def drive():
        stopping = asyncio.Event()
        maps_started = asyncio.Event()
        maps_release = asyncio.Event()
        completed = set()
        connections = set()

        async def ready_count(_route):
            return 0

        @asynccontextmanager
        async def connect(catalog):
            connections.add(catalog)
            yield SimpleNamespace(ready_count=ready_count, publish=None)

        async def dispatch(_sessions, _publish, route, limit):
            assert route.queue_class == SMALL
            assert limit == CAPACITY.small
            if route.catalog == CatalogCode.FAKE_MAPS:
                maps_started.set()
                await maps_release.wait()
                assert stopping.is_set()
            else:
                await maps_started.wait()
            completed.add(route.catalog)
            if len(completed) == 2:
                assert CatalogCode.FAKE_MAPS not in completed
                stopping.set()
                maps_release.set()
            # Keep the second turn idle until the other catalog has published.
            if route.catalog != CatalogCode.FAKE_MAPS:
                await stopping.wait()
            return True

        monkeypatch.setattr(dispatcher, "connect_publisher", connect)
        monkeypatch.setattr(dispatcher, "dispatch_batch", dispatch)
        await asyncio.wait_for(
            asyncio.gather(
                *(
                    dispatcher.dispatch_catalog(
                        None, catalog, CAPACITY, stopping, redis
                    )
                    for catalog in CatalogCode
                )
            ),
            timeout=2,
        )
        assert connections == completed == set(CatalogCode)

    run_async(drive())


@pytest.mark.parametrize("failure", ["connect", "poll"])
def test_catalog_recovers_after_broker_failure(monkeypatch, failure, redis):
    async def drive():
        stopping = asyncio.Event()
        turns, waits = [], []
        connections = 0

        async def ready_count(route):
            turns.append(route.queue_class)
            if failure == "poll" and route.queue_class == SMALL:
                raise TimeoutError
            stopping.set()
            return 0

        @asynccontextmanager
        async def connect(_catalog):
            nonlocal connections
            connections += 1
            if failure == "connect" and connections == 1:
                raise ConnectionRefusedError
            yield SimpleNamespace(ready_count=ready_count, publish=None)

        async def wait(_stopping, delay):
            waits.append(delay)
            assert len(waits) == 1

        monkeypatch.setattr(dispatcher, "connect_publisher", connect)
        monkeypatch.setattr(dispatcher, "wait_or_stop", wait)
        await dispatcher.dispatch_catalog(
            None, CatalogCode.FAKE_MAPS, CAPACITY, stopping, redis
        )
        assert connections == 2
        assert turns == ([SMALL] if failure == "connect" else [SMALL, BULK])
        assert waits == [1]

    run_async(drive())
