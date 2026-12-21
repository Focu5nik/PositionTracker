from uuid import uuid4

import httpx2
import pytest
from django.test import Client
from django.urls import reverse
from sqlalchemy.orm import Session

from apps.monolith.catalog.models import Company, Membership, Tenant
from apps.tracker.src.tracker.projects.runs.finalization import finalize_one
from apps.tracker_contract.auth import (
    PROJECTS_READ_SCOPE,
    PROJECTS_WRITE_SCOPE,
    RUNS_WRITE_SCOPE,
)
from apps.tracker_contract.runs import RUNS_PATH

from .helpers.browser import signed_in
from .helpers.tracker import authorization, cells, command, post_project, submit
from .helpers.tracker_db import plan, query, run_async, save_fixture_observations


@pytest.fixture
def reader_company(django_user_model, settings, private_key_pem):
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    tenant = Tenant.objects.create(name="Tenant", tracker_enabled=True)
    company = Company.objects.create(tenant=tenant, name="Main")
    sibling = Company.objects.create(tenant=tenant, name="Sibling")
    foreign = Company.objects.create(
        tenant=Tenant.objects.create(name="Foreign"), name="Other"
    )
    viewer = django_user_model.objects.create_user(username="run-reader")
    Membership.objects.create(user=viewer, tenant=tenant, role=Membership.Role.VIEWER)
    browser, _ = signed_in(viewer)
    return browser, company, sibling, foreign


def history_url(company, project_id=None):
    if project_id is None:
        return reverse("company-tracking-runs", args=[company.pk])
    return reverse("company-project-run-history", args=[company.pk, project_id])


def run_url(company, run_id, part=None):
    name = "company-tracking-run" if part is None else f"company-tracking-run-{part}"
    return reverse(name, args=[company.pk, run_id])


@pytest.mark.fast
def test_run_routes_reject_head(reader_company, monkeypatch):
    browser, company, _, _ = reader_company
    run_id = uuid4()

    def unexpected(*args, **kwargs):
        pytest.fail("Method rejection must happen before connecting to Tracker")

    monkeypatch.setattr(httpx2, "Client", unexpected)
    for path in (
        history_url(company),
        history_url(company, uuid4()),
        run_url(company, run_id),
        run_url(company, run_id, "summary"),
        run_url(company, run_id, "grid"),
    ):
        response = browser.head(path)
        assert response.status_code == 405
        assert response.content == b""


def tracker_headers(private_key_pem, tenant_id, company_id):
    return authorization(
        private_key_pem,
        PROJECTS_READ_SCOPE,
        PROJECTS_WRITE_SCOPE,
        RUNS_WRITE_SCOPE,
        tenant_id=tenant_id,
        company_id=company_id,
    )


def start_run(tracker, headers, catalog, key, *, single=False):
    data = command([catalog])
    if single:
        data["locations"] = data["locations"][:1]
    response = submit(tracker, headers, data, key)
    assert response.status_code == 202, response.text
    return response.json()["runs"][0]["run_id"]


def read(browser, path, **params):
    response = browser.get(path, params)
    assert response.status_code == 200, response.content
    return response.json()


@pytest.mark.integration
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_company_and_project_history_keyset_through_django(
    reader_company,
    tracker_over_http,
    settings,
    private_key_pem,
    project_payload,
    schema,
):
    settings.TRACKER_BASE_URL = tracker_over_http
    browser, company, sibling, _ = reader_company
    path = history_url(company)
    headers = tracker_headers(private_key_pem, company.tenant_id, company.pk)
    assert read(browser, path) == {
        "company_id": company.pk,
        "items": [],
        "next_cursor": None,
    }

    with httpx2.Client(base_url=tracker_over_http, trust_env=False) as tracker:
        projects = {}
        expected = {}
        for catalog in ("fake_maps", "yandex_maps"):
            _, project = post_project(
                tracker, headers, project_payload | {"catalog_code": catalog}
            )
            projects[catalog] = project["id"]
            for number in range(2):
                run_id = start_run(
                    tracker, headers, catalog, f"{catalog}-{number}", single=True
                )
                expected[run_id] = (project["id"], catalog)
        query(
            schema,
            "UPDATE tracking_runs SET accepted_at = '2026-01-01T10:00:00.123456Z'",
        )
        for tenant_id, company_id in (
            (company.tenant_id, sibling.pk),
            (company.tenant_id + 1, company.pk),
        ):
            other = tracker_headers(private_key_pem, tenant_id, company_id)
            post_project(tracker, other, project_payload)
            start_run(tracker, other, "fake_maps", "other", single=True)

        order = sorted(expected, reverse=True)
        first = read(browser, path, limit=2)
        assert [item["run_id"] for item in first["items"]] == order[:2]
        assert first["next_cursor"]
        newest = start_run(tracker, headers, "fake_maps", "new", single=True)
        second = read(browser, path, limit=2, cursor=first["next_cursor"])
        assert [item["run_id"] for item in second["items"]] == order[2:]
        assert second["next_cursor"] is None
        assert all(
            (item["project_id"], item["catalog_code"]) == expected[item["run_id"]]
            and item["status"] == "PENDING"
            for item in first["items"] + second["items"]
        )
        assert [item["run_id"] for item in read(browser, path, limit=100)["items"]] == [
            newest,
            *order,
        ]

    project_id = projects["fake_maps"]
    project_history = read(browser, history_url(company, project_id), limit=1)
    assert project_history["items"][0]["run_id"] == newest
    next_page = read(
        browser, history_url(company, project_id), cursor=project_history["next_cursor"]
    )
    assert [item["run_id"] for item in next_page["items"]] == [
        run_id for run_id in order if expected[run_id][0] == project_id
    ]
    assert browser.get(history_url(sibling, project_id)).status_code == 404
    for history in (path, history_url(company, project_id)):
        for params in ({"limit": 0}, {"limit": 101}, {"cursor": "bad"}, {"cursor": ""}):
            assert browser.get(history, params).status_code == 422


@pytest.mark.integration
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_company_filters_precede_project_and_company_limits(
    reader_company,
    tracker_over_http,
    settings,
    private_key_pem,
    project_payload,
    schema,
):
    settings.TRACKER_BASE_URL = tracker_over_http
    browser, company, _, _ = reader_company
    path = history_url(company)
    headers = tracker_headers(private_key_pem, company.tenant_id, company.pk)
    with httpx2.Client(base_url=tracker_over_http, trust_env=False) as tracker:
        for catalog in ("fake_maps", "yandex_maps"):
            post_project(tracker, headers, project_payload | {"catalog_code": catalog})
        ids = [
            start_run(tracker, headers, "fake_maps", f"day-{i}", single=True)
            for i in range(5)
        ]
        other = start_run(tracker, headers, "yandex_maps", "other", single=True)
    for run_id, instant, status in (
        (ids[0], "2026-03-28T22:59:59.999999Z", "COMPLETED"),
        (ids[1], "2026-03-28T23:00:00Z", "COMPLETED"),
        (ids[2], "2026-03-29T21:59:59.999999Z", "COMPLETED"),
        (ids[3], "2026-03-29T21:59:59.999999Z", "FAILED"),
        (ids[4], "2026-03-29T22:00:00Z", "COMPLETED"),
        (other, "2026-03-29T10:00:00Z", "COMPLETED"),
    ):
        query(
            schema,
            "UPDATE tracking_runs SET accepted_at = :instant, status = :status WHERE id = :id",
            dict(instant=instant, status=status, id=run_id),
        )
    filters = dict(
        catalog_code="fake_maps",
        status="COMPLETED",
        accepted_from="2026-03-29T00:00:00+01:00",
        accepted_before="2026-03-30T00:00:00+02:00",
    )
    assert ids[1] not in [r["run_id"] for r in read(browser, path, limit=3)["items"]]
    first = read(browser, path, limit=1, **filters)
    assert [r["run_id"] for r in first["items"]] == [ids[2]]
    second = read(browser, path, limit=1, cursor=first["next_cursor"], **filters)
    assert [r["run_id"] for r in second["items"]] == [ids[1]]
    assert second["next_cursor"] is None
    assert read(browser, path, status="RUNNING")["items"] == []
    for invalid in (
        {"status": "UNKNOWN"},
        {"catalog_code": "other"},
        {"accepted_from": "2026-03-29T00:00:00"},
        {"accepted_before": "1234567890"},
        {
            "accepted_from": filters["accepted_before"],
            "accepted_before": filters["accepted_from"],
        },
        {
            "accepted_from": filters["accepted_from"],
            "accepted_before": filters["accepted_from"],
        },
    ):
        assert browser.get(path, invalid).status_code == 422


@pytest.mark.integration
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_django_reads_running_and_partial_reports_with_pinned_project_settings(
    reader_company,
    tracker_over_http,
    settings,
    private_key_pem,
    project_payload,
    schema,
):
    settings.TRACKER_BASE_URL = tracker_over_http
    browser, company, sibling, _ = reader_company
    token_headers = tracker_headers(private_key_pem, company.tenant_id, company.pk)
    with httpx2.Client(base_url=tracker_over_http, trust_env=False) as tracker:
        project_path, project = post_project(tracker, token_headers, project_payload)
        run_id = start_run(
            tracker, token_headers, "fake_maps", "pinned-settings", single=True
        )
        updated = tracker.patch(
            project_path,
            json={
                "config_version": project["config_version"],
                "keywords": ["new"],
                "grid": {"size": 3, "radius_m": 500},
            },
            headers=token_headers,
        )
        assert updated.status_code == 200
        assert updated.json()["config_version"] == 2
        newest = start_run(
            tracker, token_headers, "fake_maps", "updated-settings", single=True
        )

    history = read(browser, history_url(company), limit=1)
    [latest] = history["items"]
    assert latest["run_id"] == newest
    assert latest["settings"] == {
        "grid": {"size": 3, "radius_m": 500},
        "keywords": ["new"],
    }
    [previous] = read(browser, history_url(company), cursor=history["next_cursor"])[
        "items"
    ]
    assert previous["run_id"] == run_id
    assert previous["settings"] == {
        "grid": project["grid"],
        "keywords": project["keywords"],
    }
    assert read(browser, history_url(sibling))["items"] == []

    assert run_async(plan(run_id))[0].check_count == 50
    save_fixture_observations(schema, run_id, 1, "FOUND", 4)
    status_path = run_url(company, run_id)
    summary_path = run_url(company, run_id, "summary")
    grid_path = run_url(company, run_id, "grid")
    running = read(browser, status_path)
    running_summary = read(browser, summary_path)
    running_grid = read(browser, grid_path)
    assert (
        running["status"]
        == running_summary["report_status"]
        == running_grid["report_status"]
        == "RUNNING"
    )
    assert running["config_version"] == 1
    assert running["config"]["grid"] == project["grid"]
    assert running["config"]["keywords"] == running_grid["keywords"]
    assert [kw["text"] for kw in running_grid["keywords"]] == project["keywords"]
    [grid] = running_grid["grids"]
    assert len(grid["points"]) == 25
    assert running_summary["coverage_pct"] == 2
    assert running_summary["avg_found_rank"] == 4
    assert {cell["state"] for cell in cells(grid)} == {"PENDING", "MEASURED"}

    query(
        schema,
        "UPDATE tracking_runs SET deadline_at = clock_timestamp() - interval '1 second'",
    )
    with Session(schema[1]) as session:
        assert finalize_one(session)
    final = read(browser, status_path)
    final_summary = read(browser, summary_path)
    final_grid = read(browser, grid_path)
    assert (
        final["status"]
        == final_summary["report_status"]
        == final_grid["report_status"]
        == "PARTIAL_FAILED"
    )
    assert final["progress_pct"] == 100
    assert final["failed_check_count"] == 49
    assert final_summary["coverage_pct"] == 2
    assert final_grid["keywords"] == running_grid["keywords"]
    assert {cell["state"] for cell in cells(final_grid["grids"][0])} == {
        "FAILED",
        "MEASURED",
    }
    for part in (None, "summary", "grid"):
        assert browser.get(run_url(sibling, run_id, part)).status_code == 404


@pytest.mark.fast
@pytest.mark.django_db
def test_read_access_is_checked_before_tracker(reader_company, monkeypatch):
    browser, company, _, foreign = reader_company
    resource_id = uuid4()

    def unexpected(*args, **kwargs):
        pytest.fail("Denied request reached Tracker")

    monkeypatch.setattr(httpx2, "Client", unexpected)
    Tenant.objects.filter(pk=company.tenant_id).update(tracker_enabled=False)
    for target, status in ((company, 403), (foreign, 404)):
        paths = (
            history_url(target),
            history_url(target, resource_id),
            run_url(target, resource_id),
            run_url(target, resource_id, "summary"),
            run_url(target, resource_id, "grid"),
        )
        for path in paths:
            assert browser.get(path).status_code == status
    assert Client().get(history_url(company)).status_code == 403


@pytest.mark.fast
@pytest.mark.django_db
def test_history_retry_preserves_pagination_and_checks_company(
    reader_company, monkeypatch
):
    browser, company, sibling, _ = reader_company
    client_class = httpx2.Client
    called = []

    def handle(request):
        assert request.url.path == RUNS_PATH
        called.append(dict(request.url.params))
        if len(called) == 1:
            raise httpx2.ReadTimeout("timeout", request=request)
        owner = company if len(called) == 2 else sibling
        return httpx2.Response(
            200, json={"company_id": owner.pk, "items": [], "next_cursor": None}
        )

    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handle), **kwargs),
    )
    params = {
        "limit": "3",
        "cursor": "opaque",
        "catalog_code": "fake_maps",
        "status": "FAILED",
        "accepted_from": "2026-03-29T00:00:00+01:00",
        "accepted_before": "2026-03-30T00:00:00+02:00",
    }
    assert read(browser, history_url(company), **params)["items"] == []
    assert called == [params] * 2
    assert browser.get(history_url(company)).status_code == 404
