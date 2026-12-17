import os
import socket
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
from uuid import uuid4

import pytest
from redis import Redis
from redis.backoff import NoBackoff
from redis.retry import Retry

from apps.tracker.src.tracker.check_delivery import quota as quota_module
from apps.tracker.src.tracker.check_delivery.quota import (
    QuotaDecision,
    QuotaStatus,
    RedisQuota,
    dispatcher_redis,
    pause_remaining,
)
from apps.tracker.src.tracker.projects.runs.policy import (
    QueueClass,
    deadline_seconds,
    size_class,
)
from apps.tracker_contract.catalog import CatalogCode

from .helpers.tracker_db import run_async


@pytest.mark.fast
@pytest.mark.parametrize(
    "count,queue_class,rate,seconds",
    [
        (10, "small", 3, 600),
        (1000, "small", 3, 600),
        (1001, "bulk", 2, 751),
        (10000, "bulk", 2, 7500),
    ],
)
def test_size_and_deadline_boundaries(count, queue_class, rate, seconds):
    assert size_class(count) == queue_class
    assert deadline_seconds(count, rate) == seconds


@pytest.mark.fast
@pytest.mark.parametrize(
    "last,expected",
    [
        (QuotaDecision(QuotaStatus.ALLOWED, 0), 0),
        (QuotaDecision(QuotaStatus.RATE_LIMITED, 0.001), 0.001),
        (QuotaDecision(QuotaStatus.PAUSED, 0.1), 0.1),
        (QuotaDecision(QuotaStatus.UNAVAILABLE, 5.2), 5.2),
    ],
)
def test_worker_rechecks_slot_with_one_shared_wait_budget(monkeypatch, last, expected):
    worker = RedisQuota(Mock())
    worker.acquire = Mock(
        side_effect=[
            QuotaDecision(QuotaStatus.RATE_LIMITED, 1),
            QuotaDecision(QuotaStatus.RATE_LIMITED, 0.5),
            last,
        ]
    )
    sleeps = []
    monkeypatch.setattr(quota_module, "monotonic", lambda: sum(sleeps))
    monkeypatch.setattr(quota_module, "sleep", sleeps.append)
    assert worker.wait_seconds(CatalogCode.FAKE_MAPS, QueueClass.SMALL) == expected
    assert sleeps == [1, 0.5]
    assert worker.acquire.call_count == 3


@pytest.mark.fast
def test_short_catalog_pause_interrupts_slot_wait(monkeypatch):
    worker = RedisQuota(Mock())
    worker.acquire = Mock(
        side_effect=[
            QuotaDecision(QuotaStatus.RATE_LIMITED, 0.2),
            QuotaDecision(QuotaStatus.PAUSED, 0.1),
        ]
    )
    sleeps = []
    monkeypatch.setattr(quota_module, "sleep", sleeps.append)
    assert worker.wait_seconds(CatalogCode.FAKE_MAPS, QueueClass.SMALL) == 0.1
    assert sleeps == [0.2]


@pytest.mark.fast
@pytest.mark.parametrize(
    "reply,expected",
    [
        ([b"rate_limited", 200], QuotaDecision(QuotaStatus.RATE_LIMITED, 0.2)),
        (["allowed", 0], QuotaDecision(QuotaStatus.ALLOWED, 0)),
    ],
)
def test_acquire_reads_redis_list(reply, expected):
    worker = RedisQuota(Mock())
    worker.script.return_value = reply
    assert worker.acquire(CatalogCode.FAKE_MAPS, QueueClass.SMALL) == expected


@pytest.mark.fast
def test_acquire_rejects_reversed_redis_fields():
    worker = RedisQuota(Mock())
    worker.script.return_value = [200, b"rate_limited"]
    with pytest.raises(ValueError, match="Invalid Redis quota response"):
        worker.acquire(CatalogCode.FAKE_MAPS, QueueClass.SMALL)


@pytest.mark.fast
def test_unavailable_redis_returns_backoff():
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        with Redis(
            host="127.0.0.1",
            port=unavailable.getsockname()[1],
            socket_connect_timeout=0.2,
            retry=Retry(NoBackoff(), 0),
        ) as client:
            decision = RedisQuota(client).acquire(
                CatalogCode.FAKE_MAPS, QueueClass.SMALL
            )
            assert decision.status == QuotaStatus.UNAVAILABLE
            assert 5 <= decision.delay <= 5.5


@pytest.mark.delivery
@pytest.mark.race
@pytest.mark.skipif(
    os.getenv("RUN_TRACKER_ASYNC_TESTS") != "1", reason="requires Redis"
)
def test_real_redis_shares_quota_between_replicas_and_catalogs():
    namespace = f"test:v010:{uuid4().hex}"
    url = os.getenv("TRACKER_REDIS_URL", "redis://redis:6379/0")
    prefix = f"{namespace}:{{{CatalogCode.FAKE_MAPS}}}"
    bulk_starts = f"{prefix}:bulk:starts"
    small_starts = f"{prefix}:small:starts"
    small_demand = f"{prefix}:small:demand"
    with Redis.from_url(url) as client, Redis.from_url(url) as replica_client:
        first, second = (
            RedisQuota(client, namespace),
            RedisQuota(replica_client, namespace),
        )

        def take(index):
            quota = first if index % 2 else second
            return quota.acquire(CatalogCode.FAKE_MAPS, QueueClass.BULK).delay

        with ThreadPoolExecutor(max_workers=8) as pool:
            waits = list(pool.map(take, range(20)))
        assert waits.count(0) == 5
        assert all(0 <= delay <= 1 for delay in waits)
        assert (
            first.acquire(CatalogCode.YANDEX_MAPS, QueueClass.SMALL).status
            == QuotaStatus.ALLOWED
        )
        assert (
            first.acquire(CatalogCode.FAKE_MAPS, QueueClass.SMALL).status
            == QuotaStatus.RATE_LIMITED
        )

        client.delete(bulk_starts)
        client.zadd(bulk_starts, {f"expired-{index}": 0 for index in range(5)})
        client.set(small_demand, "1", px=60_000)
        assert [take(0) for _ in range(3)].count(0) == 2
        assert client.zscore(bulk_starts, "expired-0") is None
        small = [
            first.acquire(CatalogCode.FAKE_MAPS, QueueClass.SMALL).delay
            for _ in range(4)
        ]
        assert small.count(0) == 3

        client.delete(bulk_starts, small_starts, small_demand)
        assert [take(1) for _ in range(6)].count(0) == 5


@pytest.mark.delivery
@pytest.mark.race
@pytest.mark.skipif(
    os.getenv("RUN_TRACKER_ASYNC_TESTS") != "1", reason="requires Redis"
)
def test_concurrent_pauses_keep_longest_delay_for_both_classes():
    namespace = f"test:pause:{uuid4().hex}"
    url = os.getenv("TRACKER_REDIS_URL", "redis://redis:6379/0")
    catalog = CatalogCode.YANDEX_MAPS
    with Redis.from_url(url) as client:
        first, second = RedisQuota(client, namespace), RedisQuota(client, namespace)
        with ThreadPoolExecutor(max_workers=2) as pool:
            longer = pool.submit(first.pause, catalog, 60)
            shorter = pool.submit(second.pause, catalog, 1)
            longer.result()
            shorter.result()
        second.pause(catalog, 2)

        async def read_pauses():
            async with dispatcher_redis() as redis:
                assert 55 < await pause_remaining(redis, catalog, namespace) <= 60
                assert (
                    await pause_remaining(redis, CatalogCode.FAKE_MAPS, namespace) == 0
                )

        run_async(read_pauses())
        assert first.acquire(catalog, QueueClass.SMALL).status == QuotaStatus.PAUSED
        assert 55 < first.wait_seconds(catalog, QueueClass.SMALL) <= 60
        assert 55 < second.wait_seconds(catalog, QueueClass.BULK) <= 60
        assert first.wait_seconds(CatalogCode.FAKE_MAPS, QueueClass.BULK) == 0
