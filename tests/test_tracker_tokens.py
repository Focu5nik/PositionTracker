import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)

from apps.monolith.integrations.tracker import tokens as tracker_tokens

pytestmark = pytest.mark.fast


@pytest.mark.parametrize(
    ("tenant_id", "company_id", "scopes"),
    [(1, None, ["tracker:whoami"]), (2**63 - 1, 2**63 - 1, ["tracker:projects:read"])],
)
def test_issuer_signs_the_supplied_context_and_scopes(
    tenant_id, company_id, scopes, private_key_pem, public_key_pem, monkeypatch
):
    monkeypatch.setattr(tracker_tokens, "time", lambda: 2_000_000_000)

    token = tracker_tokens.issue_tracker_token(
        tenant_id=tenant_id,
        company_id=company_id,
        scopes=scopes,
        private_key_pem=private_key_pem,
    )
    claims = jwt.decode(
        token,
        public_key_pem,
        algorithms=["RS256"],
        issuer="positiontracker-dev",
        audience="positiontracker-tracker",
        options={"verify_exp": False},
    )
    expected = {
        "iss": "positiontracker-dev",
        "aud": "positiontracker-tracker",
        "sub": "positiontracker-monolith",
        "exp": 2_000_000_060,
        "tenant_id": tenant_id,
        "scopes": scopes,
    }
    if company_id is not None:
        expected["company_id"] = company_id
    assert claims == expected


@pytest.mark.parametrize("company_id", [True, 0, 2**63])
def test_issuer_rejects_invalid_company_id(company_id, private_key_pem):
    with pytest.raises(ValueError, match="company ID"):
        tracker_tokens.issue_tracker_token(
            tenant_id=1,
            company_id=company_id,
            scopes=[],
            private_key_pem=private_key_pem,
        )


@pytest.mark.parametrize("tenant_id", [True, 0, 2**63])
def test_issuer_rejects_invalid_tenant_id(tenant_id, private_key_pem):
    with pytest.raises(ValueError, match="tenant ID"):
        tracker_tokens.issue_tracker_token(
            tenant_id=tenant_id, scopes=[], private_key_pem=private_key_pem
        )


def test_issuer_rejects_missing_public_or_undersized_key(public_key_pem):
    small_key = generate_private_key(public_exponent=65537, key_size=1024)
    small_key_pem = small_key.private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    ).decode()
    for key_pem in ("", public_key_pem, small_key_pem):
        with pytest.raises(ValueError, match="TRACKER_PRIVATE_KEY"):
            tracker_tokens.issue_tracker_token(
                tenant_id=1, scopes=[], private_key_pem=key_pem
            )
