import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from unittest.mock import Mock

import httpx2
import pytest
from sqlalchemy.orm import Session

from apps.tracker.src.tracker.jobs.execution import execute_check
from apps.tracker.src.tracker.jobs.ranking import detect_position
from apps.tracker.src.tracker.providers import yandex_maps
from apps.tracker.src.tracker.providers.contract import (
    PermanentProviderError,
    ProviderNotImplementedError,
    SearchItem,
    SearchRequest,
    TemporaryProviderError,
)
from apps.tracker.src.tracker.providers.router import ProviderRouter
from apps.tracker_contract.auth import RUNS_WRITE_SCOPE
from apps.tracker_contract.catalog import CatalogCode

from .helpers.observations import get_check, persisted_check
from .helpers.tracker import authorization, command, post_project, submit
from .helpers.tracker_db import plan, query, run_async

SEARCH = SearchRequest(
    CatalogCode.YANDEX_MAPS, 101, "кофе & чай", 53.866152, 27.521146, 1, 1, "222", 3
)


def page(ids=("111", 222, "333"), **changes):
    items = [
        {"type": "business", "index": i, "id": place_id, "chain": {"id": "222"}}
        for i, place_id in enumerate(ids)
    ]
    if items:
        items[0]["relatedAdverts"] = {"nearbyOnCard": [{"id": "222"}]}
        items[0]["advert"] = {"isPriorityCampaign": True}
    results = {
        "requestQuery": SEARCH.keyword,
        "requestBounds": [[27.498394, 53.85242874], [27.543898, 53.87987074]],
        "resultsCount": len(items),
        "requestResults": 25,
        "items": items,
    } | changes
    state = json.dumps({"stack": [{"results": results}]}, ensure_ascii=False)
    return f'<script>{{"irrelevant":1}}</script><script type="application/json">{state}</script>'


@pytest.fixture
def transport(monkeypatch):
    monkeypatch.setenv("TRACKER_YANDEX_MAPS_ENABLED", "1")
    handler = Mock()
    with httpx2.Client(transport=httpx2.MockTransport(handler)) as client:
        monkeypatch.setattr(yandex_maps, "_worker_client", lambda: client)
        yield handler


@pytest.mark.fast
@pytest.mark.parametrize("flag", ["0", "", "true"])
def test_disabled_without_explicit_opt_in(transport, monkeypatch, flag):
    monkeypatch.setenv("TRACKER_YANDEX_MAPS_ENABLED", flag)
    with pytest.raises(ProviderNotImplementedError):
        ProviderRouter().search(SEARCH)
    transport.assert_not_called()


@pytest.mark.fast
def test_search_reuses_cookies_and_sends_only_search_parameters(transport):
    transport.side_effect = [
        httpx2.Response(
            200, html=page(), headers={"Set-Cookie": "example=one; Path=/"}
        ),
        httpx2.Response(200, html=page()),
    ]
    result = ProviderRouter().search(SEARCH)
    ProviderRouter().search(SEARCH)
    first, second = [call.args[0] for call in transport.call_args_list]
    assert first.method == "GET"
    assert str(first.url).split("?")[0] == "https://yandex.by/maps/"
    assert dict(first.url.params) == {
        "ll": "27.521146,53.866152",
        "spn": "0.045504,0.027442",
        "text": SEARCH.keyword,
    }
    assert "cookie" not in first.headers
    assert second.headers["cookie"] == "example=one"
    assert result.items == (
        SearchItem("111", 1),
        SearchItem("222", 2),
        SearchItem("333", 3),
    )
    assert result.source_method == "yandex_maps_html"
    assert result.observed_at.utcoffset() == timedelta(0)


@pytest.mark.fast
@pytest.mark.parametrize(
    "ids,depth,outcome,rank",
    [
        ([], 0, "NO_DATA", None),
        (["111"], 1, "NO_DATA", None),
        (["111", "222"], 2, "FOUND", 2),
        (["222", "222"], 2, "AMBIGUOUS", None),
        (["111", "333", "222"], 3, "FOUND", 3),
        (["111", "333", "444", "222"], 3, "NOT_FOUND", None),
    ],
)
def test_ranking_only_counts_main_businesses_in_window(
    transport, ids, depth, outcome, rank
):
    transport.return_value = httpx2.Response(200, html=page(ids))
    result = ProviderRouter().search(SEARCH)
    assert result.complete_to_rank == len(result.items) == depth
    position = detect_position(result, SEARCH.target_place_id, SEARCH.top_n)
    assert (position.outcome, position.rank) == (outcome, rank)


@pytest.mark.fast
@pytest.mark.parametrize(
    "document",
    [
        "<html>captcha</html>",
        '<script>{"stack": [</script>',
        page() + page(),
        page(requestQuery="different"),
        page(requestBounds=[[0, 0], [1, 1]]),
        page(resultsCount=12),
        page([""]),
        page([True]),
        page().replace('"index": 1', '"index": 2'),
        page().replace('"business"', '"geo"'),
    ],
)
def test_invalid_page_cannot_become_a_position(transport, document):
    transport.return_value = httpx2.Response(200, html=document)
    with pytest.raises(PermanentProviderError, match="PROVIDER_INVALID_RESPONSE"):
        ProviderRouter().search(SEARCH)


@pytest.mark.fast
def test_wrong_media_type_and_size_limit(transport, monkeypatch):
    transport.side_effect = [
        httpx2.Response(200, text=page()),
        httpx2.Response(200, html=page()),
    ]
    with pytest.raises(PermanentProviderError, match="PROVIDER_INVALID_RESPONSE"):
        ProviderRouter().search(SEARCH)
    monkeypatch.setattr(yandex_maps, "MAX_DOCUMENT_BYTES", 100)
    with pytest.raises(PermanentProviderError, match="PROVIDER_INVALID_RESPONSE"):
        ProviderRouter().search(SEARCH)


@pytest.mark.fast
def test_legacy_listing_id_never_sent(transport):
    with pytest.raises(PermanentProviderError, match="PROVIDER_INVALID_PLACE_ID"):
        ProviderRouter().search(replace(SEARCH, target_place_id="fake_directory_101"))
    transport.assert_not_called()


@pytest.mark.fast
@pytest.mark.parametrize("status", [302, 401, 403, 404])
def test_rejection_does_not_follow_redirect_or_retry(transport, status):
    transport.return_value = httpx2.Response(status, headers={"Location": "/other"})
    with pytest.raises(PermanentProviderError, match="PROVIDER_REQUEST_REJECTED"):
        ProviderRouter().search(SEARCH)
    transport.assert_called_once()


@pytest.mark.fast
@pytest.mark.parametrize(
    "status,header,delay",
    [(429, "120", 120), (429, "bad", 60), (429, "86401", 86400), (502, "", 0)],
)
def test_retry_is_delegated_to_job(transport, status, header, delay):
    transport.return_value = httpx2.Response(status, headers={"Retry-After": header})
    with pytest.raises(TemporaryProviderError) as error:
        ProviderRouter().search(SEARCH)
    assert error.value.retry_after == delay
    transport.assert_called_once()


@pytest.mark.fast
def test_retry_after_http_date(transport):
    date = format_datetime(datetime.now(UTC) + timedelta(seconds=120), usegmt=True)
    transport.return_value = httpx2.Response(503, headers={"Retry-After": date})
    with pytest.raises(TemporaryProviderError) as error:
        ProviderRouter().search(SEARCH)
    assert 115 <= error.value.retry_after <= 120


@pytest.mark.fast
def test_transport_error_is_sanitized(transport):
    transport.side_effect = httpx2.ReadTimeout("sensitive details")
    with pytest.raises(TemporaryProviderError) as error:
        ProviderRouter().search(SEARCH)
    assert "sensitive" not in str(error.value)
    transport.assert_called_once()


@pytest.fixture
def yandex_job(schema, database_client, project_headers, private_key_pem):
    post_project(
        database_client,
        project_headers,
        {
            "catalog_code": "yandex_maps",
            "keywords": [SEARCH.keyword],
            "grid": {"size": 3, "radius_m": 1000},
        },
    )
    payload = command(["yandex_maps"])
    payload["locations"] = [
        {
            "location_id": 101,
            "latitude": str(SEARCH.latitude),
            "longitude": str(SEARCH.longitude),
            "listings": {"yandex_maps": SEARCH.target_place_id},
        }
    ]
    response = submit(
        database_client, authorization(private_key_pem, RUNS_WRITE_SCOPE), payload
    )
    assert response.status_code == 202
    run_id = response.json()["runs"][0]["run_id"]
    assert run_async(plan(run_id))[0].check_count == 9
    return get_check(
        schema,
        run_id,
        {
            "location_id": 101,
            "keyword": SEARCH.keyword,
            "row": 1,
            "col": 1,
        },
    ).id


@pytest.mark.integration(reuse_schema=True)
def test_yandex_throttle_then_success_and_duplicate_delivery(
    schema, yandex_job, transport
):
    transport.side_effect = [
        httpx2.Response(429, headers={"Retry-After": "120"}),
        httpx2.Response(200, html=page()),
    ]
    quota = Mock()
    quota.wait_seconds.return_value = 0
    with Session(schema[1]) as session:
        assert (
            execute_check(
                session, yandex_job, 1, ProviderRouter(), top_n=12, quota=quota
            )
            is None
        )
        quota.pause.assert_called_once_with(CatalogCode.YANDEX_MAPS, 120)
        [row] = query(
            schema,
            """
            SELECT available_at > now() + interval '110 seconds' AS delayed
            FROM requested_jobs
            WHERE check_id = :id AND attempt_no = 2
        """,
            {"id": yandex_job},
        )
        assert row.delayed
        query(
            schema,
            "UPDATE requested_jobs SET available_at = now() WHERE check_id = :id AND attempt_no = 2",
            {"id": yandex_job},
        )
        for _ in range(2):
            observation = execute_check(
                session, yandex_job, 2, ProviderRouter(), top_n=12, quota=quota
            )
            assert (observation.rank, observation.source_method) == (
                2,
                "yandex_maps_html",
            )
    assert transport.call_count == 2
    assert persisted_check(schema, yandex_job).status == "SUCCEEDED"


@pytest.mark.integration(reuse_schema=True)
def test_changed_html_fails_without_observation_or_retry(schema, yandex_job, transport):
    transport.return_value = httpx2.Response(200, html="<html>unexpected</html>")
    with Session(schema[1]) as session:
        assert execute_check(session, yandex_job, 1, ProviderRouter(), top_n=12) is None
    job = persisted_check(schema, yandex_job)
    assert (job.status, job.check_id) == ("FAILED", None)
    [attempt] = query(
        schema,
        "SELECT error_code FROM requested_jobs WHERE check_id = :id",
        {"id": yandex_job},
    )
    assert attempt.error_code == "PROVIDER_INVALID_RESPONSE"
