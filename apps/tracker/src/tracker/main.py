import os

from fastapi import FastAPI

from apps.tracker_contract import valid_dev_signing_key

from .core.db import lifespan
from .core.errors import register_error_handlers
from .health.router import router as health_router
from .identity.router import router as identity_router
from .projects.router import register_projects


def create_app(
    dev_signing_key: str | None = None, *, enable_dev_whoami: bool = True
) -> FastAPI:
    app = FastAPI(title="PositionTracker API", lifespan=lifespan)
    app.include_router(health_router)
    if dev_signing_key is not None:
        if not valid_dev_signing_key(dev_signing_key):
            raise RuntimeError("TRACKER_DEV_SIGNING_KEY must contain at least 32 bytes")
        if enable_dev_whoami:
            app.include_router(identity_router)
    app.state.dev_signing_key = dev_signing_key
    register_projects(app)
    register_error_handlers(app)
    return app


_enable_dev_whoami = os.getenv("TRACKER_ENABLE_DEV_WHOAMI") == "1"
_dev_signing_key = os.getenv("TRACKER_DEV_SIGNING_KEY", "")
app = create_app(
    dev_signing_key=_dev_signing_key
    if _enable_dev_whoami
    else _dev_signing_key or None,
    enable_dev_whoami=_enable_dev_whoami,
)
