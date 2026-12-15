import httpx2
import pytest
from django.test import Client

from apps.monolith.catalog.models import Company, Membership, Tenant

pytestmark = pytest.mark.django_db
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
    assert "Allow" not in response.headers
    assert_uncacheable(response)
    assert response.json() == body


@pytest.mark.parametrize("role", [Membership.Role.OWNER, Membership.Role.VIEWER])
@pytest.mark.parametrize("accept", ["text/html", "application/xml"])
@pytest.mark.parametrize("resource", ["tracking-projects", "tracking-runs"])
def test_reads_return_json_regardless_of_accept(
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
    assert_json(browser.get(url, headers={"Accept": accept}), 200, body)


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
            headers={"Accept": "text/html", **headers},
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


@pytest.mark.parametrize(
    ("resource", "allow"),
    [
        ("tracking-projects", "GET, HEAD, POST"),
        (f"tracking-projects/{RESOURCE_ID}", "GET, HEAD, PATCH"),
        ("tracking-runs", "GET, POST"),
        (f"tracking-projects/{RESOURCE_ID}/runs", "GET"),
        (f"tracking-runs/{RESOURCE_ID}", "GET"),
        (f"tracking-runs/{RESOURCE_ID}/summary", "GET"),
        (f"tracking-runs/{RESOURCE_ID}/grid", "GET"),
    ],
)
def test_method_dispatch_precedes_session_check(no_tracker, resource, allow):
    client = Client(enforce_csrf_checks=True, headers={"Accept": "application/xml"})
    url = f"/api/v1/companies/1/{resource}"
    assert_json(client.get(url), 403, {"detail": "Authentication required."})
    assert client.delete(url).status_code == 403
    csrf = client.get("/api/v1/auth/csrf").json()["csrfToken"]
    rejected = client.delete(url, headers={"X-CSRFToken": csrf})
    assert rejected.status_code == 405
    assert rejected.headers["Allow"] == allow
    for method in ("HEAD", "OPTIONS"):
        response = client.generic(method, url)
        assert response.content == b""
        assert_uncacheable(response)
        if method == "HEAD" and "HEAD" in allow:
            assert response.status_code == 403
            assert response.headers["Content-Type"] == "application/json"
            assert "Allow" not in response.headers
        else:
            assert response.status_code == 405
            assert response.headers["Content-Type"].startswith("text/html")
            assert response.headers["Allow"] == allow
