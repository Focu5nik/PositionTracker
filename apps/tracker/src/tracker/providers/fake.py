import json
from collections.abc import Callable
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import TypedDict, cast

from .contract import SearchItem, SearchRequest, SearchResult, TemporaryProviderError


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
    path = (
        Path(__file__).resolve().parents[5] / "fixtures" / "fake_provider_results.json"
    )
    return cast(ProviderFixture, json.loads(path.read_text(encoding="utf-8")))


class FakeProvider:
    def __init__(
        self,
        *,
        temporary_failure_case: str | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        fixture = _fixture()
        self._cases = {
            (
                catalog,
                f"fake_place_{case['location_id']}",
                case["keyword"],
                case["row"],
                case["col"],
            ): case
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
                request.target_place_id,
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
                SearchItem(
                    request.target_place_id if place_id == "$target" else place_id,
                    position,
                )
                for position, place_id in enumerate(
                    result["ordered_place_ids"][: request.top_n], start=1
                )
            ),
            complete_to_rank=min(result["complete_to_rank"], request.top_n),
            observed_at=self._clock(),
            source_method="fake_fixture",
        )
