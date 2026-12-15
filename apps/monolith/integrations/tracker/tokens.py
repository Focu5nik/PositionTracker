from functools import lru_cache
from time import time

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from apps.tracker_contract.auth import (
    DEV_ISSUER,
    MAX_TENANT_ID,
    MIN_RSA_KEY_BITS,
    MONOLITH_SERVICE,
    SIGNING_ALGORITHM,
    TRACKER_AUDIENCE,
)


@lru_cache(maxsize=1)
def _load_private_key(pem: str) -> RSAPrivateKey:
    error = "TRACKER_PRIVATE_KEY must contain an unencrypted RSA private PEM of at least 2048 bits"
    try:
        key = load_pem_private_key(pem.strip().encode(), password=None)
    except ValueError, TypeError, UnsupportedAlgorithm:
        raise ValueError(error) from None
    if not isinstance(key, RSAPrivateKey) or key.key_size < MIN_RSA_KEY_BITS:
        raise ValueError(error)
    return key


def issue_tracker_token(
    *,
    tenant_id: int,
    scopes: list[str],
    private_key_pem: str,
    company_id: int | None = None,
) -> str:
    if type(tenant_id) is not int or not 0 < tenant_id <= MAX_TENANT_ID:
        raise ValueError("Tracker tenant ID is out of range")
    claims = {
        "iss": DEV_ISSUER,
        "aud": TRACKER_AUDIENCE,
        "sub": MONOLITH_SERVICE,
        "exp": int(time()) + 60,
        "tenant_id": tenant_id,
        "scopes": scopes,
    }
    if company_id is not None:
        if type(company_id) is not int or not 0 < company_id <= MAX_TENANT_ID:
            raise ValueError("Tracker company ID is out of range")
        claims["company_id"] = company_id

    return jwt.encode(
        claims,
        _load_private_key(private_key_pem),
        algorithm=SIGNING_ALGORITHM,
    )
