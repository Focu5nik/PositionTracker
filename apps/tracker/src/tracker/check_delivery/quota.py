import logging
import os
from functools import lru_cache
from random import uniform
from typing import cast
from uuid import uuid4

from redis import Redis, RedisError
from redis.backoff import NoBackoff
from redis.retry import Retry

from apps.tracker_contract.catalog import CatalogCode

from ..projects.runs.policy import QueueClass, catalog_capacities

log = logging.getLogger(__name__)

PAUSE = """
if redis.call('PTTL', KEYS[1]) < tonumber(ARGV[1]) then
    redis.call('SET', KEYS[1], '1', 'PX', ARGV[1])
end
"""

ACQUIRE = """
local pause = redis.call('PTTL', KEYS[5])
if pause > 0 then return pause end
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
if delay > 0 then return math.max(1, math.ceil(delay / 1000)) end

redis.call('ZADD', own, now, ARGV[3])
redis.call('PEXPIRE', own, 1000)
return 0
"""


class RedisQuota:
    def __init__(self, client: Redis, namespace: str = "tracker:v0.10:quota") -> None:
        self.script = client.register_script(ACQUIRE)
        self.pause_script = client.register_script(PAUSE)
        self.namespace = namespace

    def pause(self, catalog: CatalogCode, seconds: int) -> None:
        try:
            self.pause_script(
                keys=[f"{self.namespace}:{{{catalog}}}:pause"], args=[seconds * 1000]
            )
        except RedisError:
            log.warning("Could not pause quota for catalog=%s", catalog)

    def wait_seconds(self, catalog: CatalogCode, queue_class: QueueClass) -> float:
        capacity = catalog_capacities()[catalog]
        other = QueueClass.BULK if queue_class == QueueClass.SMALL else QueueClass.SMALL
        prefix = f"{self.namespace}:{{{catalog}}}"
        try:
            milliseconds = cast(
                int,
                self.script(
                    keys=[
                        f"{prefix}:{queue_class}:starts",
                        f"{prefix}:{other}:starts",
                        f"{prefix}:{queue_class}:demand",
                        f"{prefix}:{other}:demand",
                        f"{prefix}:pause",
                    ],
                    args=[capacity.total, capacity.rate(queue_class), uuid4().hex],
                ),
            )
        except RedisError:
            return 5 + uniform(0, 0.5)
        return milliseconds / 1000


@lru_cache(maxsize=1)
def worker_quota() -> RedisQuota:
    return RedisQuota(
        Redis.from_url(
            os.environ.get("TRACKER_REDIS_URL", "redis://redis:6379/0"),
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
            retry=Retry(NoBackoff(), 0),
        )
    )
