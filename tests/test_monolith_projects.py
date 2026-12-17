import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import httpx2
import jwt
import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import Client
from django.urls import reverse

from apps.monolith.catalog.models import Company, Membership, Tenant
from apps.monolith.monitoring.access import (
    AuthenticationRequired,
    CompanyNotFound,
    TrackerDisabled,
    TrackingCompany,
    get_tracking_company,
)
from apps.tracker_contract.auth import MAX_TENANT_ID, PROJECTS_READ_SCOPE
from apps.tracker_contract.projects import PROJECTS_PATH

from .helpers.browser import post_run, signed_in

pytestmark = pytest.mark.django_db


@pytest.fixture
def companies(django_user_model, settings, private_key_pem):
    settings.TRACKER_PRIVATE_KEY = private_key_pem
    tenant = Tenant.objects.create(name="Tenant", tracker_enabled=True)
    company = Company.objects.create(tenant=tenant, name="Main")
    sibling = Company.objects.create(tenant=tenant, name="Sibling")
    foreign = Company.objects.create(
        tenant=Tenant.objects.create(name="Foreign"), name="Foreign"
    )
    owner = django_user_model.objects.create_user(username="project-owner")
    viewer = django_user_model.objects.create_user(username="project-viewer")
    Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)
    Membership.objects.create(user=viewer, tenant=tenant, role=Membership.Role.VIEWER)
    return company, sibling, foreign, owner, viewer


def project_url(company, project_id=None):
    if project_id is None:
        return reverse("company-tracking-projects", args=[company.pk])
    return reverse("company-tracking-project", args=[company.pk, project_id])


def write(browser, method, url, payload, csrf):
    return browser.generic(
        method,
        url,
        json.dumps(payload),
        content_type="application/json",
        headers={"X-CSRFToken": csrf},
    )


@pytest.mark.fast
def test_access_queries_membership_once_per_operation(
    companies, django_assert_num_queries
):
    company, _, foreign, owner, viewer = companies
    expected = TrackingCompany(company.pk, company.tenant_id)
    with django_assert_num_queries(1):
        assert get_tracking_company(owner, company.pk, write=True) == expected
    with django_assert_num_queries(1):
        assert get_tracking_company(viewer, company.pk, write=False) == expected
    with django_assert_num_queries(1), pytest.raises(CompanyNotFound):
        get_tracking_company(viewer, company.pk, write=True)
    with django_assert_num_queries(1), pytest.raises(CompanyNotFound):
        get_tracking_company(owner, foreign.pk, write=False)

    Tenant.objects.filter(pk=company.tenant_id).update(tracker_enabled=False)
    with django_assert_num_queries(1), pytest.raises(TrackerDisabled):
        get_tracking_company(viewer, company.pk, write=True)


@pytest.mark.fast
def test_access_rejects_anonymous_and_invalid_ids_before_query(
    companies, django_assert_num_queries
):
    company, _, _, owner, _ = companies
    with django_assert_num_queries(0):
        with pytest.raises(AuthenticationRequired):
            get_tracking_company(AnonymousUser(), company.pk, write=False)
        for invalid in (0, MAX_TENANT_ID + 1):
            with pytest.raises(CompanyNotFound):
                get_tracking_company(owner, invalid, write=True)


@pytest.mark.fast
@pytest.mark.parametrize(
    "content",
    [
        b"{",
        b"[]",
        b"{}",
        b'{"current_version":true}',
        b'{"current_version":"2"}',
        b'{"current_version":0}',
        b'{"current_version":9223372036854775808}',
    ],
)
def test_malformed_patch_conflict_is_a_gateway_error(companies, monkeypatch, content):
    company, _, _, owner, _ = companies
    browser, csrf = signed_in(owner)

    def conflict(self, request, **kwargs):
        return httpx2.Response(409, content=content, request=request)

    monkeypatch.setattr(httpx2.Client, "send", conflict)
    response = write(
        browser, "PATCH", project_url(company, uuid4()), {"config_version": 1}, csrf
    )
    assert response.status_code == 502
    assert response.json() == {"detail": "Tracker request failed."}


@pytest.mark.fast
def test_company_list_uses_membership_even_when_tracker_is_disabled(companies):
    company, sibling, foreign, owner, viewer = companies
    url = reverse("company-list")
    assert Client().get(url).status_code == 403
    browser, _ = signed_in(viewer)
    Tenant.objects.filter(pk=company.tenant_id).update(tracker_enabled=False)
    response = browser.get(url)
    assert response.status_code == 200
    assert response.json() == [
        {"id": company.pk, "name": company.name, "is_owner": False},
        {"id": sibling.pk, "name": sibling.name, "is_owner": False},
    ]
    assert "no-store" in response.headers["Cache-Control"]
    Membership.objects.filter(user=viewer).delete()
    assert browser.get(url).json() == []


@pytest.mark.fast
def test_ownership_is_scoped_to_user_and_tenant(companies, django_assert_num_queries):
    company, sibling, foreign, owner, viewer = companies
    Membership.objects.create(
        user=owner, tenant=foreign.tenant, role=Membership.Role.VIEWER
    )
    Membership.objects.create(
        user=viewer, tenant=foreign.tenant, role=Membership.Role.OWNER
    )
    browser, _ = signed_in(owner)
    with django_assert_num_queries(3):
        response = browser.get(reverse("company-list"))
    assert response.json() == [
        {"id": company.pk, "name": company.name, "is_owner": True},
        {"id": sibling.pk, "name": sibling.name, "is_owner": True},
        {"id": foreign.pk, "name": foreign.name, "is_owner": False},
    ]


@pytest.mark.fast
@pytest.mark.parametrize("detail", [False, True])
def test_project_head_uses_get_without_body(companies, monkeypatch, detail):
    company, _, _, owner, _ = companies
    browser = Client()
    browser.force_login(owner)
    url = project_url(company, uuid4() if detail else None)
    calls = []

    def handle(request):
        calls.append(request.method)
        return httpx2.Response(404 if detail else 200, json=[])

    make_client = httpx2.Client
    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: make_client(transport=httpx2.MockTransport(handle), **kwargs),
    )

    head = browser.head(url)
    assert head.status_code == (404 if detail else 200)
    assert head.content == b""
    assert "no-store" in head.headers["Cache-Control"]
    assert calls == ["GET"]


@pytest.mark.fast
def test_denied_requests_never_call_tracker(companies, monkeypatch, project_payload):
    company, sibling, foreign, owner, viewer = companies

    def unexpected(*args, **kwargs):
        pytest.fail("Denied request reached Tracker")

    monkeypatch.setattr(httpx2, "Client", unexpected)
    owner_browser, owner_csrf = signed_in(owner)
    viewer_browser, viewer_csrf = signed_in(viewer)
    project_id = uuid4()
    assert Client().get(project_url(company)).status_code == 403
    assert owner_browser.get(project_url(foreign, project_id)).status_code == 404
    assert (
        owner_browser.get(
            "/api/v1/companies/9223372036854775808/tracking-projects"
        ).status_code
        == 404
    )
    assert (
        write(
            viewer_browser, "POST", project_url(company), project_payload, viewer_csrf
        ).status_code
        == 404
    )
    assert (
        write(
            viewer_browser,
            "PATCH",
            project_url(company, project_id),
            {"config_version": 1},
            viewer_csrf,
        ).status_code
        == 404
    )
    assert (
        owner_browser.post(
            project_url(company), project_payload, content_type="application/json"
        ).status_code
        == 403
    )

    Tenant.objects.filter(pk=company.tenant_id).update(tracker_enabled=False)
    for browser, csrf in ((owner_browser, owner_csrf), (viewer_browser, viewer_csrf)):
        assert browser.get(project_url(company)).status_code == 403
        assert browser.get(project_url(company, project_id)).status_code == 403
        assert (
            write(
                browser, "POST", project_url(company), project_payload, csrf
            ).status_code
            == 403
        )
        assert (
            write(
                browser,
                "PATCH",
                project_url(company, project_id),
                {"config_version": 1},
                csrf,
            ).status_code
            == 403
        )
        assert (
            post_run(browser, company, csrf, {"catalogs": ["fake_maps"]}).status_code
            == 403
        )
        assert (
            browser.get(reverse("company-locations", args=[company.pk])).status_code
            == 200
        )
        assert browser.get(project_url(foreign)).status_code == 404


@pytest.mark.fast
@pytest.mark.parametrize(
    ("method", "attempts"), [("GET", 2), ("POST", 1), ("PATCH", 1)]
)
def test_only_project_reads_retry_on_timeout(
    companies, monkeypatch, method, attempts, project_payload
):
    company, _, _, owner, _ = companies
    browser, csrf = signed_in(owner)
    client_class = httpx2.Client
    called = []

    def handle(request):
        called.append(request.method)
        raise httpx2.ReadTimeout("timeout", request=request)

    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handle), **kwargs),
    )
    path = project_url(company, uuid4() if method == "PATCH" else None)
    response = (
        browser.get(path)
        if method == "GET"
        else write(browser, method, path, project_payload, csrf)
    )
    assert response.status_code == 504
    assert called == [method] * attempts


@pytest.mark.fast
def test_project_proxy_checks_tokens_and_response_company(
    companies, monkeypatch, rsa_key
):
    company, sibling, _, _, viewer = companies
    browser, _ = signed_in(viewer)
    client_class = httpx2.Client
    project = {
        "id": str(uuid4()),
        "tenant_id": company.tenant_id,
        "company_id": company.pk,
        "config_version": 1,
        "catalog_code": "fake_maps",
        "keywords": ["coffee"],
        "grid": {"size": 5, "radius_m": 1000},
    }

    def handle(request):
        assert request.method == "GET"
        assert request.url.path == PROJECTS_PATH
        claims = jwt.decode(
            request.headers["Authorization"].removeprefix("Bearer "),
            rsa_key.public_key(),
            algorithms=["RS256"],
            audience="positiontracker-tracker",
        )
        assert claims["tenant_id"] == company.tenant_id
        assert claims["company_id"] == company.pk
        assert claims["scopes"] == [PROJECTS_READ_SCOPE]
        return httpx2.Response(200, json=projects)

    monkeypatch.setattr(
        httpx2,
        "Client",
        lambda **kwargs: client_class(transport=httpx2.MockTransport(handle), **kwargs),
    )
    url = project_url(company)
    projects = []
    assert browser.get(url).json() == []
    projects.append(project)
    assert browser.get(url).json() == [project]
    head = browser.head(url)
    assert head.status_code == 200
    assert head.content == b""
    project["company_id"] = sibling.pk
    assert browser.get(url).status_code == 404
    project["company_id"] = company.pk
    project["config_version"] = "1"
    assert browser.get(url).status_code == 502


@pytest.mark.integration
@pytest.mark.race
@pytest.mark.e2e
@pytest.mark.django_db(transaction=True)
def test_project_crud_and_concurrent_patch_over_tracker_http(
    companies, tracker_over_http, settings, project_payload
):
    settings.TRACKER_BASE_URL = tracker_over_http
    company, sibling, _, owner, viewer = companies
    browser, csrf = signed_in(owner)
    viewer_browser, _ = signed_in(viewer)
    collection = project_url(company)
    assert viewer_browser.get(collection).json() == []
    assert (
        write(
            browser,
            "POST",
            collection,
            project_payload | {"company_id": company.pk},
            csrf,
        ).status_code
        == 422
    )
    created = write(browser, "POST", collection, project_payload, csrf)
    assert created.status_code == 201, created.content
    first = created.json()
    detail = project_url(company, first["id"])
    assert created.headers["Location"] == detail
    assert first["company_id"] == company.pk
    assert first["config_version"] == 1
    assert write(browser, "POST", collection, project_payload, csrf).status_code == 409
    assert viewer_browser.get(collection).json() == [first]
    assert viewer_browser.get(detail).json() == first
    assert viewer_browser.get(project_url(sibling)).json() == []
    sibling_detail = project_url(sibling, first["id"])
    assert viewer_browser.get(sibling_detail).status_code == 404
    assert (
        write(
            browser,
            "PATCH",
            sibling_detail,
            {"config_version": 1, "keywords": ["wrong company"]},
            csrf,
        ).status_code
        == 404
    )
    assert viewer_browser.get(detail).json() == first

    second_browser, second_csrf = signed_in(owner)
    barrier = Barrier(2, timeout=10)

    def update(params):
        client, token, keyword = params
        barrier.wait()
        return write(
            client, "PATCH", detail, {"config_version": 1, "keywords": [keyword]}, token
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(
            executor.map(
                update,
                [(browser, csrf, "latte"), (second_browser, second_csrf, "espresso")],
            )
        )
    assert sorted(response.status_code for response in responses) == [200, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["current_version"] == 2
    latest = viewer_browser.get(detail).json()
    assert latest["config_version"] == 2
    assert latest["keywords"] in (["latte"], ["espresso"])
