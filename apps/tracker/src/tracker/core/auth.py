from collections.abc import Awaitable, Callable
from typing import Annotated

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from apps.tracker_contract import (
    DEV_ISSUER,
    MAX_TENANT_ID,
    SIGNING_ALGORITHM,
    TRACKER_AUDIENCE,
)

bearer = HTTPBearer(auto_error=False)
NonBlankString = Annotated[str, StringConstraints(pattern=r"\S")]


class ServicePrincipal(BaseModel):
    sub: NonBlankString
    tenant_id: Annotated[int, Field(gt=0, le=MAX_TENANT_ID)]
    scopes: list[NonBlankString]
    exp: int


async def get_service_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> ServicePrincipal:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing service token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    key: RSAPublicKey | None = request.app.state.tracker_public_key
    if credentials is None or key is None:
        raise unauthorized

    try:
        claims = jwt.decode(
            credentials.credentials,
            key,
            algorithms=[SIGNING_ALGORITHM],
            issuer=DEV_ISSUER,
            audience=TRACKER_AUDIENCE,
            options={
                "require": ["iss", "aud", "exp", "sub", "tenant_id", "scopes"],
                "strict_aud": True,
            },
        )
        return ServicePrincipal.model_validate(claims, strict=True)
    except jwt.InvalidTokenError, ValidationError, TypeError, OverflowError:
        raise unauthorized from None


def require_scope(
    scope: str,
) -> Callable[[ServicePrincipal], Awaitable[ServicePrincipal]]:
    async def check(
        principal: Annotated[ServicePrincipal, Depends(get_service_principal)],
    ) -> ServicePrincipal:
        if scope not in principal.scopes:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Insufficient scope")
        return principal

    return check
