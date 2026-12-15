import json
import os
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from math import ceil

from apps.tracker_contract.catalog import CatalogCode


class QueueClass(StrEnum):
    SMALL = "small"
    BULK = "bulk"


@dataclass(frozen=True)
class CatalogCapacity:
    small: int
    bulk: int

    @property
    def total(self) -> int:
        return self.small + self.bulk

    def rate(self, queue_class: QueueClass) -> int:
        return self.small if queue_class == QueueClass.SMALL else self.bulk


@lru_cache(maxsize=1)
def catalog_capacities() -> dict[CatalogCode, CatalogCapacity]:
    settings = json.loads(os.environ.get("TRACKER_PROVIDER_RATES") or "{}")
    if not isinstance(settings, dict) or settings.keys() - set(CatalogCode):
        raise ValueError("TRACKER_PROVIDER_RATES must map catalog codes to start rates")
    capacities = {}
    for catalog in CatalogCode:
        rates = settings.get(catalog, {"small": 3, "bulk": 2})
        if (
            not isinstance(rates, dict)
            or rates.keys() != {"small", "bulk"}
            or any(type(rate) is not int or rate < 1 for rate in rates.values())
        ):
            raise ValueError(
                "Each provider rate needs positive integer small and bulk shares"
            )
        capacities[catalog] = CatalogCapacity(rates["small"], rates["bulk"])
    return capacities


def size_class(check_count: int) -> QueueClass:
    return QueueClass.SMALL if check_count <= 1000 else QueueClass.BULK


def deadline_seconds(check_count: int, rate: int) -> int:
    return max(600, ceil(1.5 * check_count / rate))
