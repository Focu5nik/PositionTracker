from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from apps.tracker_contract.catalog import CatalogCode


@dataclass(frozen=True)
class SearchRequest:
    catalog_code: CatalogCode
    location_id: int
    keyword: str
    latitude: float
    longitude: float
    row_no: int
    col_no: int
    target_place_id: str
    top_n: int


@dataclass(frozen=True)
class SearchItem:
    external_place_id: str
    position: int


@dataclass(frozen=True)
class SearchResult:
    items: tuple[SearchItem, ...]
    complete_to_rank: int
    observed_at: datetime
    source_method: str


class ProviderPort(Protocol):
    def search(self, request: SearchRequest) -> SearchResult: ...


class TemporaryProviderError(Exception):
    pass
