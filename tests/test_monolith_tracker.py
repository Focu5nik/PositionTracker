from unittest.mock import Mock

import httpx2
import jwt
import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.authentication import SessionAuthentication

from apps.monolith.catalog.models import Membership, Tenant
from apps.monolith.integrations.tracker import client as tracker_client
from apps.monolith.integrations.tracker import tokens as tracker_tokens

pytestmark = [pytest.mark.django_db, pytest.mark.fast]
TRACKER_URL = "http://tracker:8000/internal/v1/whoami"


@pytest.fixture
def configure_tracker(settings, private_key_pem):
    settings.TRACKER_ENABLE_DEV_WHOAMI = True
    settings.TRACKER_BASE_URL = "http://tracker:8000"
    settings.TRACKER_PRIVATE_KEY = private_key_pem


@pytest.fixture
def membership(client):
    user = get_user_model().objects.create_user(username="reader")
    tenant = Tenant.objects.create(name="Own tenant")
    client.force_login(user)
    return Membership.objects.create(
        user=user, tenant=tenant, role=Membership.Role.VIEWER
    )


@pytest.fixture
def upstream(monkeypatch, configure_tracker):
    outbound = Mock()
    outbound.client_options = []
    real_client = httpx2.Client

    def make_client(**kwargs):
        outbound.client_options.append(kwargs)
        return real_client(transport=httpx2.MockTransport(outbound), **kwargs)

    monkeypatch.setattr(httpx2, "Client", make_client)
    return outbound


def whoami_url(tenant_id):
    return reverse("tracker-whoami", args=[tenant_id])


def tracker_response(tenant_id, **extra):
    return httpx2.Response(
        200,
        request=httpx2.Request("GET", TRACKER_URL),
        json={
            "service": "positiontracker-monolith",
            "tenant_id": tenant_id,
            "scopes": ["tracker:whoami"],
            "database": "tracker_db",
            **extra,
        },
    )


def test_member_gets_identity_and_monolith_sends_a_signed_tenant_token(
    client, membership, upstream, public_key_pem, monkeypatch
):
    now = 2_000_000_000
    monkeypatch.setattr(tracker_tokens, "time", lambda: now)
    tenant_id = membership.tenant_id
    upstream.return_value = tracker_response(tenant_id, extra_field="discard")

    response = client.get(
        whoami_url(tenant_id) + "?tenant_id=42&scopes=tracker:admin",
        HTTP_X_TENANT_ID="42",
        HTTP_AUTHORIZATION="Bearer user-supplied",
    )

    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert response.json() == {
        "service": "positiontracker-monolith",
        "tenant_id": tenant_id,
        "scopes": ["tracker:whoami"],
        "database": "tracker_db",
    }
    assert upstream.call_count == 1
    outbound = upstream.call_args
    (request,) = outbound.args
    assert request.method == "GET"
    assert str(request.url) == TRACKER_URL
    assert upstream.client_options == [
        {"timeout": 2.0, "follow_redirects": False, "trust_env": False}
    ]
    scheme, token = request.headers["Authorization"].split()
    assert scheme == "Bearer"
    claims = jwt.decode(
        token,
        public_key_pem,
        algorithms=["RS256"],
        issuer="positiontracker-dev",
        audience="positiontracker-tracker",
        options={"verify_exp": False},
    )
    assert claims == {
        "iss": "positiontracker-dev",
        "aud": "positiontracker-tracker",
        "sub": "positiontracker-monolith",
        "exp": now + 60,
        "tenant_id": tenant_id,
        "scopes": ["tracker:whoami"],
    }


def test_anonymous_request_cannot_trigger_a_tracker_call(client, upstream):
    assert client.get(whoami_url(1)).status_code == 403
    assert upstream.call_count == 0


def test_foreign_missing_and_revoked_memberships_are_indistinguishable(
    client, membership, upstream, monkeypatch
):
    issuer = Mock(wraps=tracker_tokens.issue_tracker_token)
    monkeypatch.setattr(tracker_client, "issue_tracker_token", issuer)
    foreign = Tenant.objects.create(name="Foreign tenant")
    original_tenant = membership.tenant_id
    own_url = whoami_url(original_tenant)
    upstream.return_value = tracker_response(original_tenant)
    assert client.get(own_url).status_code == 200

    membership.delete()
    for tenant_id in (original_tenant, foreign.pk, 0, 2**63 - 1, 2**63):
        response = client.get(
            whoami_url(tenant_id), HTTP_X_TENANT_ID=str(original_tenant)
        )
        assert response.status_code == 404
        assert response.json() == {"detail": "Not found."}
    assert upstream.call_count == 1
    assert issuer.call_count == 1


def test_disabled_route_is_hidden_before_authentication(
    client, upstream, settings, monkeypatch, django_assert_num_queries
):
    settings.TRACKER_ENABLE_DEV_WHOAMI = False

    def unexpected(*args):
        pytest.fail("Disabled diagnostic attempted authentication")

    monkeypatch.setattr(SessionAuthentication, "authenticate", unexpected)
    with django_assert_num_queries(0):
        response = client.get(whoami_url(1), headers={"Accept": "text/html"})
    assert response.status_code == 404
    assert response.json() == {"detail": "Not found."}
    assert "no-store" in response.headers["Cache-Control"]
    assert upstream.call_count == 0


def test_identity_keeps_safe_methods_and_json(client, membership, upstream):
    url = whoami_url(membership.tenant_id)
    upstream.return_value = tracker_response(membership.tenant_id)
    head = client.head(url)
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["Content-Type"] == "application/json"
    assert "no-store" in head.headers["Cache-Control"]
    options = client.options(url)
    assert options.status_code == 200
    assert set(options.headers["Allow"].split(", ")) == {"GET", "HEAD", "OPTIONS"}
    assert client.post(url).status_code == 405
    assert upstream.call_count == 1


def test_no_request_leaves_django_if_signing_key_is_missing(
    client, membership, upstream, settings
):
    settings.TRACKER_PRIVATE_KEY = ""

    assert client.get(whoami_url(membership.tenant_id)).status_code == 503
    assert upstream.call_count == 0


def test_tracker_timeout_has_safe_response_and_next_call_can_succeed(
    client, membership, upstream
):
    tenant_id = membership.tenant_id
    upstream.side_effect = [
        httpx2.ReadTimeout("private upstream details"),
        tracker_response(tenant_id),
    ]

    timeout = client.get(whoami_url(tenant_id))
    assert timeout.status_code == 504
    assert timeout.json() == {"detail": "Tracker request timed out."}
    assert upstream.call_count == 1
    assert client.get(whoami_url(tenant_id)).status_code == 200
    assert upstream.call_count == 2


@pytest.mark.parametrize("upstream_status", [302, 401, 403, 503])
def test_tracker_http_errors_are_not_forwarded(
    client, membership, upstream, upstream_status
):
    upstream.return_value = httpx2.Response(
        upstream_status,
        request=httpx2.Request("GET", TRACKER_URL),
        json={"detail": "private upstream details"},
    )

    response = client.get(whoami_url(membership.tenant_id))
    assert response.status_code == 502
    assert response.json() == {"detail": "Tracker request failed."}


@pytest.mark.parametrize("failure", ["non-json", "invalid-shape", "wrong-tenant"])
def test_unexpected_tracker_response_is_not_forwarded(
    client, membership, upstream, failure
):
    request = httpx2.Request("GET", TRACKER_URL)
    upstream.return_value = {
        "non-json": httpx2.Response(200, request=request, text="unexpected"),
        "invalid-shape": httpx2.Response(200, request=request, json={}),
        "wrong-tenant": tracker_response(membership.tenant_id + 1),
    }[failure]

    response = client.get(whoami_url(membership.tenant_id))
    assert response.status_code == 502
    assert response.json() == {"detail": "Tracker request failed."}
