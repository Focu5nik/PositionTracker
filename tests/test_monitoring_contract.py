import httpx2
import pytest
from django.db import connection
from django.test import Client

from apps.monolith.catalog.models import Company, Membership, Tenant

pytestmark = [pytest.mark.django_db, pytest.mark.fast]
RESOURCE_ID = "b5802c73-b9f7-49b0-964f-c7fee856d963"


@pytest.fixture
def company():
    tenant = Tenant.objects.create(name="Tenant", tracker_enabled=True)
    return Company.objects.create(tenant=tenant, name="Company")


@pytest.fixture
def browser(company, django_user_model, role):
    client = Client(enforce_csrf_checks=True)
    if role is not None:
        user = django_user_model.objects.create_user(username=role)
        Membership.objects.create(user=user, tenant=company.tenant, role=role)
        client.force_login(user)
    return client


@pytest.fixture
def no_tracker(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("Rejected request reached Tracker")

    monkeypatch.setattr(httpx2, "Client", unexpected)


def assert_uncacheable(response):
    directives = {part.strip() for part in response.headers["Cache-Control"].split(",")}
    assert {
        "max-age=0",
        "no-cache",
        "no-store",
        "must-revalidate",
        "private",
    } <= directives


def assert_json(response, status, body):
    assert response.status_code == status
    assert response.headers["Content-Type"] == "application/json"
    assert_uncacheable(response)
    assert response.json() == body


@pytest.mark.parametrize("role", [Membership.Role.OWNER, Membership.Role.VIEWER])
@pytest.mark.parametrize("accept", ["application/json", "*/*"])
@pytest.mark.parametrize("resource", ["tracking-projects", "tracking-runs"])
def test_reads_support_json(
    browser, company, settings, private_key_pem, monkeypatch, accept, resource
):
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    body = (
        []
        if resource == "tracking-projects"
        else {"company_id": company.pk, "items": [], "next_cursor": None}
    )

    def respond(self, request, **kwargs):
        assert request.method == "GET"
        return httpx2.Response(200, json=body, request=request)

    monkeypatch.setattr(httpx2.Client, "send", respond)
    url = f"/api/v1/companies/{company.pk}/{resource}"
    response = browser.get(url, headers={"Accept": accept})
    assert_json(response, 200, body)
    assert "GET" in response.headers["Allow"]


@pytest.mark.parametrize("role", [Membership.Role.OWNER])
@pytest.mark.parametrize("accept", ["text/html", "application/xml"])
def test_unsupported_response_format_is_rejected(browser, company, no_tracker, accept):
    url = f"/api/v1/companies/{company.pk}/tracking-projects"
    response = browser.get(url, headers={"Accept": accept})
    assert response.status_code == 406
    assert_uncacheable(response)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("role", [Membership.Role.OWNER])
@pytest.mark.parametrize(
    ("method", "resource", "body"),
    [
        ("POST", "tracking-projects", b' { "keywords" : [] }\n'),
        ("PATCH", f"tracking-projects/{RESOURCE_ID}", b'{ "config_version": '),
    ],
)
def test_project_writes_forward_original_bytes_outside_transaction(
    browser, company, settings, private_key_pem, monkeypatch, method, resource, body
):
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    monkeypatch.setitem(connection.settings_dict, "ATOMIC_REQUESTS", True)
    calls = []

    def reject(self, request, **kwargs):
        assert not connection.in_atomic_block
        calls.append((request.method, request.content))
        return httpx2.Response(422, request=request)

    monkeypatch.setattr(httpx2.Client, "send", reject)
    csrf = browser.get("/api/v1/auth/csrf").json()["csrfToken"]
    response = browser.generic(
        method,
        f"/api/v1/companies/{company.pk}/{resource}",
        body,
        content_type="application/json; charset=utf-8",
        headers={"X-CSRFToken": csrf},
    )
    assert calls == [(method, body)]
    assert_json(response, 422, {"detail": "Invalid project settings."})


@pytest.mark.parametrize("role", [None, Membership.Role.VIEWER, Membership.Role.OWNER])
@pytest.mark.parametrize(
    ("method", "resource"),
    [
        ("POST", "tracking-projects"),
        ("PATCH", f"tracking-projects/{RESOURCE_ID}"),
        ("POST", "tracking-runs"),
    ],
)
def test_csrf_then_access_then_request_validation(
    browser, company, no_tracker, role, method, resource
):
    url = f"/api/v1/companies/{company.pk}/{resource}"
    csrf = browser.get("/api/v1/auth/csrf").json()["csrfToken"]

    def write(headers, content_type="text/plain"):
        return browser.generic(
            method,
            url,
            b"{",
            content_type=content_type,
            headers=headers,
        )

    rejected = write({})
    assert rejected.status_code == 403
    assert rejected.headers["Content-Type"].startswith("text/html")
    assert "Cache-Control" not in rejected.headers

    headers = {"X-CSRFToken": csrf}
    response = write(headers)
    if role is None:
        assert_json(response, 403, {"detail": "Authentication required."})
    elif role == Membership.Role.VIEWER:
        assert_json(response, 404, {"detail": "Company not found."})
    else:
        if resource == "tracking-runs":
            assert_json(response, 422, {"detail": "Invalid Idempotency-Key."})
            headers["Idempotency-Key"] = "browser-1"
            response = write(headers)
        assert_json(response, 415, {"detail": "Expected application/json."})
        if resource == "tracking-runs":
            invalid = write(headers, "application/json; charset=utf-8")
            assert_json(invalid, 422, {"detail": "Invalid catalogs or location_ids."})


@pytest.mark.parametrize("role", [None, Membership.Role.VIEWER])
def test_session_check_precedes_method_rejection(browser, company, no_tracker, role):
    url = f"/api/v1/companies/{company.pk}/tracking-projects"
    csrf = browser.get("/api/v1/auth/csrf").json()["csrfToken"]
    response = browser.delete(url, headers={"X-CSRFToken": csrf})
    assert_uncacheable(response)
    if role is None:
        assert_json(response, 403, {"detail": "Authentication required."})
        assert browser.options(url).status_code == 403
    else:
        assert response.status_code == 405
        assert "DELETE" not in response.headers["Allow"]
        assert response.headers["Content-Type"] == "application/json"


@pytest.mark.parametrize("role", [Membership.Role.VIEWER])
@pytest.mark.parametrize(
    ("resource", "methods"),
    [
        ("tracking-projects", {"GET", "HEAD", "POST"}),
        (f"tracking-projects/{RESOURCE_ID}", {"GET", "HEAD", "PATCH"}),
        ("tracking-runs", {"GET", "POST"}),
        (f"tracking-projects/{RESOURCE_ID}/runs", {"GET"}),
        (f"tracking-runs/{RESOURCE_ID}", {"GET"}),
        (f"tracking-runs/{RESOURCE_ID}/summary", {"GET"}),
        (f"tracking-runs/{RESOURCE_ID}/grid", {"GET"}),
    ],
)
def test_options_describes_route_without_tracker(
    browser, company, no_tracker, resource, methods
):
    url = f"/api/v1/companies/{company.pk}/{resource}"
    response = browser.options(url)
    assert response.status_code == 200
    assert set(response.headers["Allow"].split(", ")) == methods | {"OPTIONS"}
    assert response.json()["renders"] == ["application/json"]
    assert_uncacheable(response)
