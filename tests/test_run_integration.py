import json
from uuid import uuid4

import httpx2
import jwt
import pytest
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.urls import reverse
from pydantic import ValidationError

from apps.monolith.catalog.models import (
    Company,
    Location,
    LocationListing,
    Membership,
    Tenant,
)
from apps.tracker_contract.auth import PROJECTS_READ_SCOPE, RUNS_WRITE_SCOPE
from apps.tracker_contract.runs import INTERNAL_RUNS_PATH

from .helpers.browser import issue_csrf, post_login, post_run, signed_in
from .helpers.tracker import CATALOGS, authorization, cells, get_run, post_project
from .helpers.tracker_db import counts, plan, run_async
from .tracker_process import process, wait_until


@pytest.fixture
def owner_branch(django_user_model, settings, private_key_pem):
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    tenant = Tenant.objects.create(name="Company tenant", tracker_enabled=True)
    company = Company.objects.create(tenant=tenant, name="Owner company")
    owner = django_user_model.objects.create_user(username="owner")
    Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)
    branch = Location.objects.create(
        company=company, name="Branch", latitude="90", longitude="-180"
    )
    LocationListing.objects.create(
        location=branch, catalog_code="fake_maps", external_place_id="map-1"
    )
    return owner, company, branch


@pytest.mark.fast
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "path", "upstream_status", "status", "detail"),
    [
        (
            "POST",
            "tracking-projects",
            409,
            409,
            "A project already exists for this company and catalog.",
        ),
        ("PATCH", "tracking-projects/{id}", 409, 409, "Project version conflict."),
        (
            "POST",
            "tracking-runs",
            409,
            409,
            "Idempotency key already used with different catalogs.",
        ),
        (
            "POST",
            "tracking-runs",
            404,
            404,
            "A selected catalog has no Tracker project.",
        ),
        ("GET", "tracking-runs/{id}", 404, 404, "Resource not found."),
        ("PATCH", "tracking-projects/{id}", 404, 404, "Project not found."),
        ("POST", "tracking-projects", 422, 422, "Invalid project settings."),
        ("PATCH", "tracking-projects/{id}", 422, 422, "Invalid project settings."),
        ("GET", "tracking-runs", 422, 422, "Invalid history pagination."),
        ("GET", "tracking-projects/{id}/runs", 422, 422, "Invalid history pagination."),
        ("GET", "tracking-runs/{id}/grid", 422, 502, "Tracker request failed."),
        ("POST", "tracking-runs", 422, 502, "Tracker request failed."),
        ("GET", "tracking-projects", 409, 502, "Tracker request failed."),
    ],
)
def test_tracker_errors_depend_on_operation(
    owner_branch,
    monkeypatch,
    project_payload,
    method,
    path,
    upstream_status,
    status,
    detail,
):
    owner, company, _ = owner_branch
    browser, csrf = signed_in(owner)
    calls = []

    def reject(self, request, **kwargs):
        calls.append(request.method)
        return httpx2.Response(
            upstream_status,
            json={"detail": "private upstream details", "current_version": 2**63 - 1},
            request=request,
        )

    monkeypatch.setattr(httpx2.Client, "send", reject)
    url = f"/api/v1/companies/{company.pk}/{path.format(id=uuid4())}"
    if method == "GET":
        response = browser.get(url)
    elif path == "tracking-runs":
        response = post_run(browser, company, csrf, {"catalogs": ["fake_maps"]})
    else:
        payload = (
            project_payload
            if method == "POST"
            else {"config_version": 1, "keywords": ["tea"]}
        )
        response = browser.generic(
            method,
            url,
            json.dumps(payload),
            content_type="application/json",
            headers={"X-CSRFToken": csrf},
        )
    expected = {"detail": detail}
    if method == "PATCH" and status == 409:
        expected["current_version"] = 2**63 - 1
    assert calls == [method]
    assert response.exception is True
    assert response.status_code == status
    assert response.json() == expected
    assert "no-store" in response.headers["Cache-Control"]


@pytest.mark.fast
@pytest.mark.django_db(transaction=True)
def test_retry_posts_exact_command_and_never_logs_secrets(
    owner_branch, monkeypatch, rsa_key, caplog
):
    owner, company, branch = owner_branch
    browser, csrf = signed_in(owner)
    calls = []
    client_class = httpx2.Client

    def handle(request):
        assert not connection.in_atomic_block
        calls.append((request.headers, request.content))
        if len(calls) == 1:
            raise httpx2.ReadTimeout("first attempt timed out", request=request)
        signed = request.headers["Authorization"].removeprefix("Bearer ")
        claims = jwt.decode(
            signed,
            rsa_key.public_key(),
            algorithms=["RS256"],
            audience="positiontracker-tracker",
        )
        assert claims["tenant_id"] == company.tenant_id
        assert claims["company_id"] == company.id
        assert claims["scopes"] == [RUNS_WRITE_SCOPE]
        assert request.url.path == INTERNAL_RUNS_PATH
        return httpx2.Response(
            202,
            json={
                "runs": [
                    {
                        "run_id": str(uuid4()),
                        "catalog_code": "fake_maps",
                        "config_version": 1,
                        "status": "PENDING",
                    }
                ]
            },
        )

    def make_client(**kwargs):
        assert kwargs == {"timeout": 2.0, "follow_redirects": False, "trust_env": False}
        return client_class(transport=httpx2.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx2, "Client", make_client)
    response = post_run(
        browser,
        company,
        csrf,
        {"catalogs": ["fake_maps"], "location_ids": [branch.id]},
        "x" * 128,
    )
    assert response.status_code == 202
    header, body = calls[0]
    assert calls == [(header, body), (header, body)]
    assert header["Idempotency-Key"] == "x" * 128
    assert header["Authorization"] not in caplog.text
    assert "company_id" not in json.loads(body)
    assert b'"latitude":"90.000000"' in body
    assert b'"longitude":"-180.000000"' in body
    assert b'"fake_maps":"map-1"' in body


@pytest.mark.fast
@pytest.mark.django_db
def test_only_session_owner_can_send_valid_selection(
    owner_branch, django_user_model, monkeypatch
):
    owner, company, branch = owner_branch

    def fail(*args, **kwargs):
        pytest.fail("Invalid request reached Tracker")

    monkeypatch.setattr(
        "apps.monolith.monitoring.runs.service.TrackerClient.submit_runs", fail
    )
    browser, csrf = signed_in(owner)
    payload = {"catalogs": ["fake_maps"]}
    assert post_run(browser, company, "", payload).status_code == 403
    assert post_run(browser, company, csrf, payload, "").status_code == 422
    assert (
        post_run(browser, company, csrf, payload, "duplicate,duplicate").status_code
        == 422
    )

    outsider = Company.objects.create(
        tenant=Tenant.objects.create(name="Foreign"),
        name="Foreign company",
    )
    foreign_branch = Location.objects.create(
        company=outsider, name="Foreign branch", latitude=0, longitude=0
    )
    inactive = Location.objects.create(
        company=company, name="Inactive", latitude=0, longitude=0, is_active=False
    )
    assert post_run(browser, outsider, csrf, payload).status_code == 404

    for override in (
        {"catalogs": []},
        {"catalogs": ["fake_maps", "fake_maps"]},
        {"catalogs": ["unknown"]},
        {"location_ids": []},
        {"location_ids": None},
        {"location_ids": [branch.id, branch.id]},
        {"location_ids": [foreign_branch.id]},
        {"location_ids": [inactive.id]},
        {"location_ids": [9999]},
    ):
        assert post_run(browser, company, csrf, payload | override).status_code == 422
    hidden = post_run(
        browser, company, csrf, payload | {"location_ids": [foreign_branch.id]}
    )
    missing = post_run(browser, company, csrf, payload | {"location_ids": [9999]})
    expected = {"detail": "Select active branches of this company."}
    assert hidden.json() == missing.json() == expected
    assert hidden.exception is True

    branch.is_active = False
    branch.save(update_fields=["is_active"])
    assert post_run(browser, company, csrf, payload).status_code == 422
    viewer = django_user_model.objects.create_user(username="viewer")
    Membership.objects.create(
        user=viewer, tenant_id=company.tenant_id, role=Membership.Role.VIEWER
    )
    reader, csrf = signed_in(viewer)
    assert post_run(reader, company, csrf, payload).status_code == 404
    assert post_run(Client(), company, csrf, payload).status_code == 403


@pytest.mark.integration
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_browser_to_tracker_to_planner(
    schema, tracker_over_http, settings, private_key_pem, monkeypatch, tmp_path
):
    settings.TRACKER_BASE_URL = tracker_over_http
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    monkeypatch.setenv("DEMO_OWNER_PASSWORD", "fixture-owner")
    monkeypatch.setenv("DEMO_VIEWER_PASSWORD", "fixture-viewer")
    call_command("seed_demo")
    company = Company.objects.get()
    owner = Membership.objects.get(role="owner").user
    write = authorization(
        private_key_pem,
        "tracker:projects:write",
        tenant_id=company.tenant_id,
        company_id=company.id,
    )
    read = authorization(
        private_key_pem,
        PROJECTS_READ_SCOPE,
        tenant_id=company.tenant_id,
        company_id=company.id,
    )

    with httpx2.Client(base_url=tracker_over_http, trust_env=False) as tracker:
        for catalog in CATALOGS:
            post_project(
                tracker,
                write,
                {
                    "catalog_code": catalog,
                    "keywords": ["coffee", "espresso"],
                    "grid": {"size": 5, "radius_m": 1000},
                },
            )
        browser, csrf = signed_in(owner)
        response = post_run(browser, company, csrf, {"catalogs": CATALOGS})
        assert response.status_code == 202, response.content
        assert counts(schema) == (3, 3, 75, 0)

        runs = response.json()["runs"]
        assert [run["catalog_code"] for run in runs] == sorted(CATALOGS)
        with process(
            "tracker.jobs.planning.poller", tmp_path / "planner.log"
        ) as planner:
            wait_until(lambda: counts(schema)[-1] == 450, planner)
        for run in runs:
            report = get_run(tracker, read, run)
            assert report["check_count"] == 150
            assert report["skipped_location_ids"] == []
        assert counts(schema) == (3, 3, 75, 450)
        replay = post_run(browser, company, csrf, {"catalogs": CATALOGS[::-1]})
        assert [run["run_id"] for run in replay.json()["runs"]] == [
            run["run_id"] for run in runs
        ]
        assert {run["status"] for run in replay.json()["runs"]} == {"RUNNING"}
        assert (
            post_run(browser, company, csrf, {"catalogs": CATALOGS[:1]}).status_code
            == 409
        )


@pytest.mark.integration
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_v013_company_acceptance(owner_branch, tracker_over_http, settings):
    settings.TRACKER_BASE_URL = tracker_over_http
    owner, company, branch = owner_branch
    sibling = Company.objects.create(tenant=company.tenant, name="Sibling")
    foreign = Company.objects.create(
        tenant=Tenant.objects.create(name="Foreign", tracker_enabled=True),
        name="Foreign company",
    )
    owner.set_password("fixture-owner")
    owner.save(update_fields=["password"])

    browser = Client(enforce_csrf_checks=True)
    login = post_login(
        browser,
        {"username": owner.username, "password": "fixture-owner"},
        HTTP_X_CSRFTOKEN=issue_csrf(browser),
    )
    assert login.status_code == 200
    csrf = login.json()["csrfToken"]
    companies = browser.get("/api/v1/companies")
    assert companies.status_code == 200
    assert companies.json() == [
        {"id": company.pk, "name": company.name, "is_owner": True},
        {"id": sibling.pk, "name": sibling.name, "is_owner": True},
    ]
    company_id = companies.json()[0]["id"]
    base = f"/api/v1/companies/{company_id}"
    projects = f"{base}/tracking-projects"
    headers = {"X-CSRFToken": csrf}
    created = browser.post(
        projects,
        {
            "catalog_code": "fake_maps",
            "keywords": ["coffee"],
            "grid": {"size": 5, "radius_m": 1000},
        },
        content_type="application/json",
        headers=headers,
    )
    assert created.status_code == 201
    project_id = created.json()["id"]
    project_url = f"{projects}/{project_id}"
    assert created.headers["Location"] == project_url
    update = {"config_version": 1, "keywords": ["espresso", "latte"]}
    updated = browser.patch(
        project_url, update, content_type="application/json", headers=headers
    )
    assert updated.status_code == 200
    current = updated.json()
    assert current["config_version"] == 2
    assert current["keywords"] == update["keywords"]

    denied_update = {"config_version": 2, "keywords": ["wrong company"]}
    for denied_company in (foreign, sibling):
        denied = f"/api/v1/companies/{denied_company.pk}/tracking-projects/{project_id}"
        assert browser.get(denied).status_code == 404
        assert (
            browser.patch(
                denied, denied_update, content_type="application/json", headers=headers
            ).status_code
            == 404
        )
    unchanged = browser.get(project_url)
    assert unchanged.status_code == 200
    assert unchanged.json() == current

    history_url = f"{base}/tracking-runs"
    missing = post_run(browser, company, csrf, {"catalogs": ["yandex_maps"]}, "missing")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "A selected catalog has no Tracker project."}
    accepted = browser.post(
        history_url,
        {"catalogs": ["fake_maps"], "location_ids": [branch.pk]},
        content_type="application/json",
        headers=headers | {"Idempotency-Key": "v013-acceptance"},
    )
    assert accepted.status_code == 202
    [receipt] = accepted.json()["runs"]
    history = browser.get(history_url, {"limit": 1})
    assert history.status_code == 200
    assert history.json()["company_id"] == company_id
    [entry] = history.json()["items"]
    assert entry["run_id"] == receipt["run_id"]
    assert entry["project_id"] == project_id
    assert history.json()["next_cursor"] is None
    run_url = f"{history_url}/{entry['run_id']}"
    status = browser.get(run_url)
    summary = browser.get(f"{run_url}/summary")
    grid = browser.get(f"{run_url}/grid")
    for response in (status, summary, grid):
        assert response.status_code == 200
        assert response.json()["run_id"] == entry["run_id"]
    assert status.json()["status"] == "PENDING"
    assert status.json()["config_version"] == receipt["config_version"] == 2
    assert summary.json()["report_status"] == "PENDING"
    assert summary.json()["total_checks"] == 0
    assert summary.json()["coverage_pct"] is None
    assert grid.json()["report_status"] == "PENDING"
    assert [keyword["text"] for keyword in grid.json()["keywords"]] == current[
        "keywords"
    ]
    [branch_grid] = grid.json()["grids"]
    assert branch_grid["location_id"] == branch.pk
    assert len(branch_grid["points"]) == 25
    assert branch_grid["keyword_results"] == []

    [planned] = run_async(plan(receipt["run_id"]))
    assert planned.check_count == 50
    [running] = browser.get(history_url).json()["items"]
    assert running["run_id"] == entry["run_id"]
    assert running["status"] == "RUNNING"
    status = browser.get(run_url).json()
    summary = browser.get(f"{run_url}/summary").json()
    grid = browser.get(f"{run_url}/grid").json()
    assert (
        status["status"]
        == summary["report_status"]
        == grid["report_status"]
        == "RUNNING"
    )
    assert (
        status["check_count"]
        == status["pending_check_count"]
        == summary["total_checks"]
        == 50
    )
    assert status["config_version"] == 2
    [running_grid] = grid["grids"]
    assert running_grid["location_id"] == branch.pk
    assert len(cells(running_grid)) == 50
    assert {cell["state"] for cell in cells(running_grid)} == {"PENDING"}
    sibling_history = browser.get(f"/api/v1/companies/{sibling.pk}/tracking-runs")
    assert sibling_history.json()["items"] == []

    for denied_company in (foreign, sibling):
        other_history = f"/api/v1/companies/{denied_company.pk}/tracking-runs"
        for suffix in ("", "/summary", "/grid"):
            assert (
                browser.get(f"{other_history}/{entry['run_id']}{suffix}").status_code
                == 404
            )


@pytest.mark.integration
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("lost_responses", [1, 2])
def test_v013_replays_committed_batch_after_lost_response(
    owner_branch, tracker_over_http, settings, schema, monkeypatch, lost_responses
):
    settings.TRACKER_BASE_URL = tracker_over_http
    owner, company, _ = owner_branch
    browser, csrf = signed_in(owner)
    catalogs = ["fake_maps", "yandex_maps"]
    for catalog in catalogs:
        created = browser.post(
            reverse("company-tracking-projects", args=[company.pk]),
            {
                "catalog_code": catalog,
                "keywords": ["coffee"],
                "grid": {"size": 5, "radius_m": 1000},
            },
            content_type="application/json",
            headers={"X-CSRFToken": csrf},
        )
        assert created.status_code == 201
    assert counts(schema)[0] == 0
    client_class = httpx2.Client
    commands = []
    committed = []

    with client_class(timeout=2.0, trust_env=False) as tracker:

        def drop_response(request):
            response = tracker.send(request)
            assert response.status_code == 202
            commands.append((request.headers["Idempotency-Key"], request.content))
            committed.append([row["run_id"] for row in response.json()["runs"]])
            assert counts(schema)[0] == len(catalogs)
            if len(committed) <= lost_responses:
                raise httpx2.ReadTimeout(
                    "response lost after acceptance", request=request
                )
            return response

        with monkeypatch.context() as patch:
            patch.setattr(
                httpx2,
                "Client",
                lambda **kwargs: client_class(
                    transport=httpx2.MockTransport(drop_response), **kwargs
                ),
            )
            response = post_run(
                browser, company, csrf, {"catalogs": catalogs}, "lost-response"
            )
            assert response.status_code == (202 if lost_responses == 1 else 504)
            assert len(commands) == 2
            assert commands[0] == commands[1]
            assert committed[0] == committed[1]
            assert len(set(committed[0])) == len(catalogs)
            if lost_responses == 1:
                assert [row["run_id"] for row in response.json()["runs"]] == committed[
                    0
                ]
            else:
                assert response.json() == {"detail": "Tracker request timed out."}

    replay = post_run(
        browser, company, csrf, {"catalogs": catalogs[::-1]}, "lost-response"
    )
    assert replay.status_code == 202
    assert [row["run_id"] for row in replay.json()["runs"]] == committed[0]
    reject = post_run(
        browser, company, csrf, {"catalogs": catalogs[:1]}, "lost-response"
    )
    assert reject.status_code == 409
    assert counts(schema)[0] == len(catalogs)


@pytest.mark.fast
@pytest.mark.django_db
@pytest.mark.parametrize(
    ("failure", "attempts", "status", "detail"),
    [
        ("timeout", 2, 504, "Tracker request timed out."),
        ("connection", 1, 502, "Tracker request failed."),
        ("upstream error", 1, 502, "Tracker request failed."),
        ("invalid JSON", 1, 502, "Tracker request failed."),
        ("missing key", 0, 503, "Tracker integration unavailable."),
    ],
)
def test_v013_history_http_failures(
    owner_branch, monkeypatch, settings, failure, attempts, status, detail
):
    owner, company, _ = owner_branch
    browser, _ = signed_in(owner)
    client_class = httpx2.Client
    called = []

    def handle(request):
        called.append(request.method)
        if failure == "timeout":
            raise httpx2.ReadTimeout("private upstream details", request=request)
        if failure == "connection":
            raise httpx2.ConnectError("private upstream details", request=request)
        if failure == "upstream error":
            return httpx2.Response(500, text="private upstream details")
        return httpx2.Response(200, text="private upstream details")

    if failure == "missing key":
        settings.TRACKER_PRIVATE_KEY = ""
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handle), **kwargs),
    )
    response = browser.get(reverse("company-tracking-runs", args=[company.pk]))
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert called == ["GET"] * attempts


@pytest.mark.fast
@pytest.mark.django_db
def test_invalid_branch_data_is_rejected_before_tracker(owner_branch, monkeypatch):
    owner, company, branch = owner_branch
    LocationListing.objects.filter(location=branch).update(external_place_id="   ")

    def fail(*args, **kwargs):
        pytest.fail("Invalid branch data reached Tracker")

    monkeypatch.setattr(
        "apps.monolith.monitoring.runs.service.TrackerClient.submit_runs", fail
    )
    browser, csrf = signed_in(owner)
    response = post_run(browser, company, csrf, {"catalogs": ["fake_maps"]})
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid branch coordinates or listings."}
    assert response.exception is True


@pytest.mark.fast
@pytest.mark.django_db
def test_validation_error_after_command_build_is_not_a_branch_error(
    owner_branch, monkeypatch
):
    owner, company, _ = owner_branch
    error = ValidationError.from_exception_data("Unexpected client error", [])

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(
        "apps.monolith.monitoring.runs.service.TrackerClient.submit_runs", fail
    )
    browser, csrf = signed_in(owner)
    with pytest.raises(ValidationError) as caught:
        post_run(browser, company, csrf, {"catalogs": ["fake_maps"]})
    assert caught.value is error
