import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from apps.tracker_contract.auth import MIN_RSA_KEY_BITS

from .core.db import database_url
from .core.errors import register_error_handlers
from .grids.router import router as grids_router
from .health.router import router as health_router
from .identity.router import router as identity_router
from .projects.router import register_projects
from .reporting.router import router as reporting_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    engine = create_async_engine(
        database_url(), pool_pre_ping=True, hide_parameters=True
    )
    app.state.sessions = async_sessionmaker(engine)
    try:
        yield
    finally:
        await engine.dispose()


def create_app(
    public_key_pem: str | None = None, *, enable_dev_whoami: bool = True
) -> FastAPI:
    app = FastAPI(title="PositionTracker API", lifespan=lifespan)
    app.include_router(health_router)
    public_key = None
    if public_key_pem is not None:
        error = (
            "TRACKER_PUBLIC_KEY must contain an RSA public PEM of at least 2048 bits"
        )
        try:
            public_key = load_pem_public_key(public_key_pem.strip().encode())
        except ValueError, UnsupportedAlgorithm:
            raise RuntimeError(error) from None
        if (
            not isinstance(public_key, RSAPublicKey)
            or public_key.key_size < MIN_RSA_KEY_BITS
        ):
            raise RuntimeError(error)
        if enable_dev_whoami:
            app.include_router(identity_router)
    app.state.tracker_public_key = public_key
    app.include_router(grids_router)
    register_projects(app)
    app.include_router(reporting_router)
    register_error_handlers(app)
    return app


_enable_dev_whoami = os.getenv("TRACKER_ENABLE_DEV_WHOAMI") == "1"
_public_key_pem = os.getenv("TRACKER_PUBLIC_KEY", "")
app = create_app(
    public_key_pem=_public_key_pem if _enable_dev_whoami else _public_key_pem or None,
    enable_dev_whoami=_enable_dev_whoami,
)
