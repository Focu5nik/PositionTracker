from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, StringConstraints, ValidationError

from apps.tracker_contract.auth import DEV_ISSUER, SIGNING_ALGORITHM, TRACKER_AUDIENCE
from apps.tracker_contract.catalog import CatalogId

bearer = HTTPBearer(auto_error=False)
NonBlankString = Annotated[str, StringConstraints(pattern=r"\S")]


class ServicePrincipal(BaseModel):
    sub: NonBlankString
    tenant_id: CatalogId
    scopes: list[NonBlankString]
    exp: int


class CompanyPrincipal(ServicePrincipal):
    company_id: CatalogId


def invalid_service_token() -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing service token",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_service_claims(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> dict[str, Any]:
    key: RSAPublicKey | None = request.app.state.tracker_public_key
    if credentials is None or key is None:
        raise invalid_service_token()

    try:
        return jwt.decode(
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
    except jwt.InvalidTokenError, TypeError, OverflowError:
        raise invalid_service_token() from None


ServiceClaims = Annotated[dict[str, Any], Depends(get_service_claims)]


async def get_service_principal(claims: ServiceClaims) -> ServicePrincipal:
    try:
        return ServicePrincipal.model_validate(claims, strict=True)
    except ValidationError:
        raise invalid_service_token() from None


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


def require_company_scope(
    scope: str,
) -> Callable[[Request, dict[str, Any]], Awaitable[CompanyPrincipal]]:
    async def check(request: Request, claims: ServiceClaims) -> CompanyPrincipal:
        try:
            principal = CompanyPrincipal.model_validate(claims, strict=True)
        except ValidationError:
            raise invalid_service_token() from None
        if scope not in principal.scopes:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Insufficient scope")
        if "company_id" in request.query_params:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="company_id must come from the service token",
            )
        return principal

    return check
