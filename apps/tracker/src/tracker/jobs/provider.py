import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Protocol, TypedDict, cast

from apps.tracker_contract import CatalogCode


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


class FixtureResult(TypedDict):
    complete_to_rank: int
    ordered_place_ids: list[str]


class FixtureCase(FixtureResult):
    id: str
    location_id: int
    keyword: str
    row: int
    col: int


class FixtureProject(TypedDict):
    platforms: list[str]


class ProviderFixture(TypedDict):
    project: FixtureProject
    top_n: int
    cases: list[FixtureCase]
    default_provider_result: FixtureResult


@cache
def _fixture() -> ProviderFixture:
    path = Path(__file__).resolve().parents[5] / "fixtures" / "fake_provider_results.json"
    return cast(ProviderFixture, json.loads(path.read_text(encoding="utf-8")))


def fixture_top_n() -> int:
    return _fixture()["top_n"]


class FakeProvider:
    def __init__(
        self,
        *,
        temporary_failure_case: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        fixture = _fixture()
        self._cases = {
            (catalog, case["location_id"], case["keyword"], case["row"], case["col"]): case
            for catalog in fixture["project"]["platforms"]
            for case in fixture["cases"]
        }
        self._default = fixture["default_provider_result"]
        self._temporary_failure_case = temporary_failure_case
        self._clock = clock or (lambda: datetime.now(UTC))

    def search(self, request: SearchRequest) -> SearchResult:
        case = self._cases.get(
            (
                request.catalog_code,
                request.location_id,
                request.keyword,
                request.row_no,
                request.col_no,
            )
        )
        if case is not None and case["id"] == self._temporary_failure_case:
            raise TemporaryProviderError("Simulated provider failure")
        result: FixtureResult = self._default if case is None else case
        return SearchResult(
            items=tuple(
                SearchItem(request.target_place_id if place_id == "$target" else place_id, position)
                for position, place_id in enumerate(
                    result["ordered_place_ids"][:request.top_n], start=1
                )
            ),
            complete_to_rank=min(result["complete_to_rank"], request.top_n),
            observed_at=self._clock(),
            source_method="fake_fixture",
        )
