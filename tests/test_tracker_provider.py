from dataclasses import replace

import pytest

from apps.tracker.src.tracker.jobs.ranking import PositionOutcome, detect_position
from apps.tracker.src.tracker.providers.contract import (
    ProviderNotImplementedError,
    SearchItem,
    SearchRequest,
    SearchResult,
    TemporaryProviderError,
)
from apps.tracker.src.tracker.providers.fake import FakeProvider
from apps.tracker.src.tracker.providers.router import PROVIDERS, ProviderRouter
from apps.tracker_contract.catalog import CatalogCode

from .helpers.observations import FIXTURE, OBSERVED_AT

pytestmark = pytest.mark.fast


def request_for(case):
    return SearchRequest(
        catalog_code=CatalogCode.FAKE_MAPS,
        location_id=case["location_id"],
        keyword=case["keyword"],
        latitude=55.75,
        longitude=37.61,
        row_no=case["row"],
        col_no=case["col"],
        target_place_id=f"fake_place_{case['location_id']}",
        top_n=FIXTURE["top_n"],
    )


@pytest.fixture(params=[FakeProvider], ids=["fake_fixture"])
def provider_adapter(request):
    return request.param(clock=lambda: OBSERVED_AT)


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_provider_search_contract(provider_adapter, case):
    request = request_for(case)
    result = provider_adapter.search(request)
    positions = [item.position for item in result.items]
    assert positions == sorted(set(positions))
    assert all(1 <= position <= request.top_n for position in positions)
    assert all(item.external_place_id for item in result.items)
    assert 0 <= result.complete_to_rank <= request.top_n
    assert positions[: result.complete_to_rank] == list(
        range(1, result.complete_to_rank + 1)
    )
    assert result.observed_at.utcoffset() is not None
    assert result.source_method


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_fixture_ranking(case):
    request = request_for(case)
    provider = FakeProvider(clock=lambda: OBSERVED_AT)
    result = provider.search(request)
    assert provider.search(request) == result
    assert result.complete_to_rank == case["complete_to_rank"]
    assert [item.external_place_id for item in result.items] == case[
        "ordered_place_ids"
    ]
    assert result.observed_at == OBSERVED_AT
    assert result.source_method == "fake_fixture"
    position = detect_position(result, request.target_place_id, request.top_n)
    assert {"outcome": position.outcome, "rank": position.rank} == case["expected"]


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_demo_cases_follow_the_listing_across_local_location_ids(case):
    request = request_for(case)
    provider = FakeProvider(clock=lambda: OBSERVED_AT)
    local = replace(request, location_id=case["location_id"] - 100)
    assert provider.search(local) == provider.search(request)


def test_unrelated_listing_with_same_local_id_gets_default_result():
    request = replace(request_for(FIXTURE["cases"][0]), target_place_id="other")
    assert FakeProvider().search(request).items[4] == SearchItem("other", 5)


def test_fake_provider_truncates_window_and_can_simulate_one_scenario():
    request = request_for(FIXTURE["cases"][0])
    result = FakeProvider().search(replace(request, top_n=1))
    assert result.items == (SearchItem("c01", 1),)
    assert result.complete_to_rank == 1

    provider = FakeProvider(temporary_failure_case="found_rank_2")
    with pytest.raises(TemporaryProviderError):
        provider.search(request)
    assert provider.search(replace(request, keyword="other")).items[4] == (
        SearchItem(request.target_place_id, 5)
    )


def test_router_covers_all_catalogs_and_preserves_fake_results():
    assert set(PROVIDERS) == set(CatalogCode)
    request = request_for(FIXTURE["cases"][0])
    result = ProviderRouter().search(request)
    assert result.source_method == "fake_fixture"
    assert result.items == FakeProvider().search(request).items


@pytest.mark.parametrize("code", ["yandex_maps", "2gis_maps"])
def test_unimplemented_catalog_never_falls_back_to_fixture(code, monkeypatch):
    monkeypatch.delenv("TRACKER_YANDEX_MAPS_ENABLED", raising=False)
    request = replace(request_for(FIXTURE["cases"][0]), catalog_code=CatalogCode(code))
    with pytest.raises(ProviderNotImplementedError, match=f"^{code}$"):
        ProviderRouter().search(request)


def test_ranking_uses_supplied_position_and_ignores_matches_outside_window():
    result = SearchResult(
        (SearchItem("target", 12), SearchItem("target", 13)), 0, OBSERVED_AT, "test"
    )
    position = detect_position(result, "target", 12)
    assert (position.outcome, position.rank) == (PositionOutcome.FOUND, 12)
    position = detect_position(result, "target", 11)
    assert (position.outcome, position.rank) == (PositionOutcome.NO_DATA, None)
