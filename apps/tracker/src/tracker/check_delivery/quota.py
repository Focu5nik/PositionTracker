import logging
import os
from collections.abc import Awaitable
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from random import uniform
from time import monotonic, sleep
from typing import cast
from uuid import uuid4

from redis import Redis, RedisError
from redis.asyncio import Redis as AsyncRedis
from redis.asyncio.retry import Retry as AsyncRetry
from redis.backoff import NoBackoff
from redis.retry import Retry

from apps.tracker_contract.catalog import CatalogCode

from ..projects.runs.policy import QueueClass, catalog_capacities

log = logging.getLogger(__name__)

NAMESPACE = "tracker:v0.10:quota"
WORKER_WAIT_BUDGET = 1.5

PAUSE = """
if redis.call('PTTL', KEYS[1]) < tonumber(ARGV[1]) then
    redis.call('SET', KEYS[1], '1', 'PX', ARGV[1])
end
"""

ACQUIRE = """
local pause = redis.call('PTTL', KEYS[5])
if pause > 0 then return {'paused', pause} end
local window = 1000000
local time = redis.call('TIME')
local now = tonumber(time[1]) * window + tonumber(time[2])
local own, other, own_demand, other_demand = unpack(KEYS)
local total_limit, class_limit = tonumber(ARGV[1]), tonumber(ARGV[2])

redis.call('SET', own_demand, '1', 'PX', 1500)
redis.call('ZREMRANGEBYSCORE', own, '-inf', now - window)
redis.call('ZREMRANGEBYSCORE', other, '-inf', now - window)
local own_count = redis.call('ZCARD', own)
local other_count = redis.call('ZCARD', other)
local competing = redis.call('PTTL', other_demand)

local function wait_for_slot(key, index)
    local entry = redis.call('ZRANGE', key, index, index, 'WITHSCORES')
    if #entry == 0 then return window end
    return tonumber(entry[2]) + window - now
end

local delay = 0
if own_count + other_count >= total_limit then
    delay = math.min(wait_for_slot(own, 0), wait_for_slot(other, 0))
end
if competing > 0 and own_count >= class_limit then
    local class_delay = wait_for_slot(own, own_count - class_limit)
    delay = math.max(delay, math.min(class_delay, competing * 1000))
end
if delay > 0 then return {'rate_limited', math.ceil(delay / 1000)} end

redis.call('ZADD', own, now, ARGV[3])
redis.call('PEXPIRE', own, 1000)
return {'allowed', 0}
"""


class QuotaStatus(StrEnum):
    ALLOWED = "allowed"
    RATE_LIMITED = "rate_limited"
    PAUSED = "paused"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class QuotaDecision:
    status: QuotaStatus
    delay: float


def pause_key(catalog: CatalogCode, namespace: str) -> str:
    return f"{namespace}:{{{catalog}}}:pause"


def redis_url() -> str:
    return os.environ.get("TRACKER_REDIS_URL", "redis://redis:6379/0")


def dispatcher_redis() -> AsyncRedis:
    return AsyncRedis.from_url(
        redis_url(),
        socket_connect_timeout=0.5,
        socket_timeout=0.5,
        retry=AsyncRetry(NoBackoff(), 0),
    )


async def pause_remaining(
    client: AsyncRedis, catalog: CatalogCode, namespace: str = NAMESPACE
) -> float:
    ttl = await cast(Awaitable[int], client.pttl(pause_key(catalog, namespace)))
    return max(0, ttl) / 1000


class RedisQuota:
    def __init__(self, client: Redis, namespace: str = NAMESPACE) -> None:
        self.script = client.register_script(ACQUIRE)
        self.pause_script = client.register_script(PAUSE)
        self.namespace = namespace

    def pause(self, catalog: CatalogCode, seconds: int) -> None:
        try:
            self.pause_script(
                keys=[pause_key(catalog, self.namespace)], args=[seconds * 1000]
            )
        except RedisError:
            log.warning("Could not pause quota for catalog=%s", catalog)

    def wait_seconds(self, catalog: CatalogCode, queue_class: QueueClass) -> float:
        deadline = monotonic() + WORKER_WAIT_BUDGET
        while True:
            decision = self.acquire(catalog, queue_class)
            if decision.status != QuotaStatus.RATE_LIMITED:
                return decision.delay
            if monotonic() + decision.delay > deadline:
                return decision.delay
            sleep(decision.delay)

    def acquire(self, catalog: CatalogCode, queue_class: QueueClass) -> QuotaDecision:
        capacity = catalog_capacities()[catalog]
        other = QueueClass.BULK if queue_class == QueueClass.SMALL else QueueClass.SMALL
        prefix = f"{self.namespace}:{{{catalog}}}"
        try:
            status, milliseconds = cast(
                list[bytes | str | int],
                self.script(
                    keys=[
                        f"{prefix}:{queue_class}:starts",
                        f"{prefix}:{other}:starts",
                        f"{prefix}:{queue_class}:demand",
                        f"{prefix}:{other}:demand",
                        pause_key(catalog, self.namespace),
                    ],
                    args=[capacity.total, capacity.rate(queue_class), uuid4().hex],
                ),
            )
        except RedisError:
            return QuotaDecision(QuotaStatus.UNAVAILABLE, 5 + uniform(0, 0.5))
        if not isinstance(status, (bytes, str)) or not isinstance(milliseconds, int):
            raise ValueError("Invalid Redis quota response")
        if isinstance(status, bytes):
            status = status.decode()
        return QuotaDecision(QuotaStatus(status), milliseconds / 1000)


@lru_cache(maxsize=1)
def worker_quota() -> RedisQuota:
    return RedisQuota(
        Redis.from_url(
            redis_url(),
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            retry=Retry(NoBackoff(), 0),
        )
    )
