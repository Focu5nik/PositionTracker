from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE

from ...core.auth import ServicePrincipal, require_scope
from ...core.db import get_db
from .. import PROJECTS_PATH
from . import service
from .schemas import RunRead, RunReceipt

RUNS_PATH = "/api/v1/runs"
IDEMPOTENCY_HEADER = "Idempotency-Key"
router = APIRouter(
    tags=["runs"],
    responses={
        401: {"description": "Invalid or missing service token"},
        403: {"description": "Insufficient scope"},
        503: {"description": "Database unavailable"},
    },
)
ReadPrincipal = Annotated[ServicePrincipal, Depends(require_scope(PROJECTS_READ_SCOPE))]
WritePrincipal = Annotated[
    ServicePrincipal, Depends(require_scope(PROJECTS_WRITE_SCOPE))
]
Session = Annotated[AsyncSession, Depends(get_db)]
IdempotencyKey = Annotated[
    str,
    Header(
        alias=IDEMPOTENCY_HEADER,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z0-9._~-]+$",
    ),
]


@router.post(
    f"{PROJECTS_PATH}/{{project_id}}/runs",
    status_code=status.HTTP_202_ACCEPTED,
    responses={
        202: {"headers": {"Location": {"schema": {"type": "string"}}}},
        404: {"description": "Project not found"},
        409: {"description": "Unsupported project grid radius"},
        422: {"description": "Invalid Idempotency-Key or non-empty request body"},
    },
)
async def start_run(
    project_id: UUID,
    key: IdempotencyKey,
    principal: WritePrincipal,
    session: Session,
    request: Request,
    response: Response,
) -> RunReceipt:
    if len(request.headers.getlist(IDEMPOTENCY_HEADER)) != 1:
        raise HTTPException(422, "Send exactly one Idempotency-Key header")
    if await request.body():
        raise HTTPException(422, "Run request must have an empty body")
    try:
        run = await service.start_run(session, principal.tenant_id, project_id, key)
    except service.UnsupportedRunGrid:
        raise HTTPException(
            409, "Update the project grid radius before starting a run"
        ) from None
    response.headers["Location"] = f"{RUNS_PATH}/{run.run_id}"
    return run


@router.get(
    f"{RUNS_PATH}/{{run_id}}", responses={404: {"description": "Run not found"}}
)
async def read_run(run_id: UUID, principal: ReadPrincipal, session: Session) -> RunRead:
    run = await service.read_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run
