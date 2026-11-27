import asyncio
import os
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx2
import jwt
import pytest
import uvicorn
from django.core.management import call_command
from django.db import connection
from django.test import Client
from django.urls import reverse

from apps.monolith.catalog.models import (
    Company,
    Location,
    LocationListing,
    Membership,
    Tenant,
)
from apps.tracker.src.tracker.main import create_app
from apps.tracker_contract import (
    INTERNAL_RUNS_PATH,
    PROJECTS_READ_SCOPE,
    RUNS_WRITE_SCOPE,
)

from .test_tracker_projects import authorization, post_project
from .test_tracker_runs import CATALOGS, counts, get_run


@pytest.fixture
def owner_branch(django_user_model, settings, private_key_pem):
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    tenant = Tenant.objects.create(name="Company tenant")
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


def signed_in(owner):
    browser = Client(enforce_csrf_checks=True)
    browser.force_login(owner)
    return browser, browser.get(reverse("auth-csrf")).json()["csrfToken"]


def post(browser, company, csrf, payload, key="browser-1"):
    return browser.post(
        reverse("company-tracking-runs", args=[company.pk]),
        payload,
        content_type="application/json",
        headers={"X-CSRFToken": csrf, "Idempotency-Key": key},
    )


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
    response = post(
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
    assert b'"latitude":"90.000000"' in body
    assert b'"longitude":"-180.000000"' in body
    assert b'"fake_maps":"map-1"' in body


@pytest.mark.django_db
def test_only_session_owner_can_send_valid_selection(
    owner_branch, django_user_model, monkeypatch
):
    owner, company, branch = owner_branch

    def fail(*args, **kwargs):
        pytest.fail("Invalid request reached Tracker")

    monkeypatch.setattr("apps.monolith.catalog.run_views.submit_tracking_runs", fail)
    browser, csrf = signed_in(owner)
    payload = {"catalogs": ["fake_maps"]}
    assert post(browser, company, "", payload).status_code == 403
    assert post(browser, company, csrf, payload, "").status_code == 422
    assert (
        post(browser, company, csrf, payload, "duplicate,duplicate").status_code == 422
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
    assert post(browser, outsider, csrf, payload).status_code == 404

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
        assert post(browser, company, csrf, payload | override).status_code == 422
    hidden = post(
        browser, company, csrf, payload | {"location_ids": [foreign_branch.id]}
    )
    missing = post(browser, company, csrf, payload | {"location_ids": [9999]})
    assert hidden.json() == missing.json()

    branch.is_active = False
    branch.save(update_fields=["is_active"])
    assert post(browser, company, csrf, payload).status_code == 422
    viewer = django_user_model.objects.create_user(username="viewer")
    Membership.objects.create(
        user=viewer, tenant_id=company.tenant_id, role=Membership.Role.VIEWER
    )
    reader, csrf = signed_in(viewer)
    assert post(reader, company, csrf, payload).status_code == 404
    assert post(Client(), company, csrf, payload).status_code == 403


@pytest.fixture
def tracker_over_http(schema, public_key_pem):
    app = create_app(public_key_pem=public_key_pem, enable_dev_whoami=False)
    server = uvicorn.Server(
        uvicorn.Config(app, loop="none", access_log=False, log_level="warning")
    )
    with (
        socket.create_server(("127.0.0.1", 0)) as listener,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        started = executor.submit(
            asyncio.run,
            server.serve(sockets=[listener]),
            loop_factory=asyncio.SelectorEventLoop,
        )
        try:
            deadline = time.monotonic() + 8
            while (
                not server.started
                and not started.done()
                and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            started.result(timeout=8)


@pytest.mark.django_db(transaction=True)
def test_browser_to_tracker_to_planner(
    schema, tracker_over_http, settings, private_key_pem, monkeypatch
):
    settings.TRACKER_BASE_URL = tracker_over_http
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    monkeypatch.setenv("DEMO_OWNER_PASSWORD", "fixture-owner")
    monkeypatch.setenv("DEMO_VIEWER_PASSWORD", "fixture-viewer")
    call_command("seed_demo")
    company = Company.objects.get()
    owner = Membership.objects.get(role="owner").user
    write = authorization(
        private_key_pem, "tracker:projects:write", tenant_id=company.tenant_id
    )
    read = authorization(
        private_key_pem, PROJECTS_READ_SCOPE, tenant_id=company.tenant_id
    )

    with httpx2.Client(base_url=tracker_over_http, trust_env=False) as tracker:
        for catalog in CATALOGS:
            post_project(
                tracker,
                write,
                {
                    "company_id": company.pk,
                    "catalog_code": catalog,
                    "keywords": ["coffee", "espresso"],
                    "grid": {"size": 5, "radius_m": 1000},
                },
            )
        browser, csrf = signed_in(owner)
        response = post(browser, company, csrf, {"catalogs": CATALOGS})
        assert response.status_code == 202, response.content
        assert counts(schema) == (3, 3, 75, 0)

        runs = response.json()["runs"]
        assert [run["catalog_code"] for run in runs] == sorted(CATALOGS)
        env = os.environ | {"PYTHONPATH": str(Path("apps/tracker/src").resolve())}
        for run in runs:
            result = subprocess.run(
                [sys.executable, "-m", "tracker.jobs.plan", "--run-id", run["run_id"]],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert result.returncode == 0, result.stderr
            assert "RUNNING checks=150" in result.stdout
            report = get_run(tracker, read, run)
            assert report["check_count"] == 150
            assert report["skipped_location_ids"] == []
        assert counts(schema) == (3, 3, 75, 450)
        replay = post(browser, company, csrf, {"catalogs": CATALOGS[::-1]})
        assert [run["run_id"] for run in replay.json()["runs"]] == [
            run["run_id"] for run in runs
        ]
        assert {run["status"] for run in replay.json()["runs"]} == {"RUNNING"}
        assert (
            post(browser, company, csrf, {"catalogs": CATALOGS[:1]}).status_code == 409
        )
