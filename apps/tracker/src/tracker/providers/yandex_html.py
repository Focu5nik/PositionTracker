import json
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError

from .contract import PermanentProviderError, SearchItem, SearchRequest, SearchResult

SPAN = (0.045504, 0.027442)
BOUNDS_TOLERANCE_DEGREES = 0.00005


class _Business(BaseModel):
    model_config = ConfigDict(strict=True)

    type: Literal["business"]
    id: str | int
    index: int


class _Results(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    requestQuery: str
    requestBounds: list[list[float]]
    resultsCount: int
    items: list[_Business]


class _SearchPage(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[object] = []
        self.in_script = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.in_script = tag == "script"

    def handle_endtag(self, tag: str) -> None:
        self.in_script = False

    def handle_data(self, data: str) -> None:
        if not self.in_script or '"stack"' not in data:
            return
        try:
            state = json.loads(data)
        except ValueError, RecursionError:
            return
        if not isinstance(state, dict) or not isinstance(state.get("stack"), list):
            return
        for layer in state["stack"]:
            if isinstance(layer, dict) and "results" in layer:
                self.results.append(layer["results"])


def _matches_bounds(bounds: list[list[float]], request: SearchRequest) -> bool:
    if len(bounds) != 2 or any(len(point) != 2 for point in bounds):
        return False
    return all(
        abs(actual - (center + sign * span / 2)) <= BOUNDS_TOLERANCE_DEGREES
        for point, sign in zip(bounds, (-1, 1))
        for actual, center, span in zip(
            point, (request.longitude, request.latitude), SPAN
        )
    )


def parse_search_page(document: bytes, request: SearchRequest) -> SearchResult:
    page = _SearchPage()
    try:
        page.feed(document.decode("utf-8"))
        page.close()
        if len(page.results) != 1:
            raise PermanentProviderError("PROVIDER_INVALID_RESPONSE")
        results = _Results.model_validate(page.results[0])
    except UnicodeError, ValidationError, RecursionError:
        raise PermanentProviderError("PROVIDER_INVALID_RESPONSE") from None

    if (
        results.requestQuery != request.keyword
        or not _matches_bounds(results.requestBounds, request)
        or results.resultsCount != len(results.items)
    ):
        raise PermanentProviderError("PROVIDER_INVALID_RESPONSE")

    items = []
    for index, business in enumerate(results.items[: request.top_n]):
        place_id = str(business.id)
        if business.index != index or not (place_id.isascii() and place_id.isdecimal()):
            raise PermanentProviderError("PROVIDER_INVALID_RESPONSE")
        items.append(SearchItem(place_id, business.index + 1))

    return SearchResult(
        items=tuple(items),
        complete_to_rank=len(items),
        observed_at=datetime.now(UTC),
        source_method="yandex_maps_html",
    )
