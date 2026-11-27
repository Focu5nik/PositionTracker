from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENCY_PATTERN,
    INTERNAL_RUNS_PATH,
    MAX_IDEMPOTENCY_LENGTH,
    MONOLITH_SERVICE,
    PROJECTS_READ_SCOPE,
    RUNS_WRITE_SCOPE,
    RunBatchReceipt,
    RunCommand,
)

from ...core.auth import ServicePrincipal, require_scope
from ...core.db import get_db
from . import service
from .schemas import RunRead

RUNS_PATH = "/api/v1/runs"
router = APIRouter(tags=["runs"])
ReadPrincipal = Annotated[ServicePrincipal, Depends(require_scope(PROJECTS_READ_SCOPE))]
WritePrincipal = Annotated[ServicePrincipal, Depends(require_scope(RUNS_WRITE_SCOPE))]
Session = Annotated[AsyncSession, Depends(get_db)]
IdempotencyKey = Annotated[
    str,
    Header(
        alias=IDEMPOTENCY_HEADER,
        min_length=1,
        max_length=MAX_IDEMPOTENCY_LENGTH,
        pattern=f"^{IDEMPOTENCY_PATTERN}$",
    ),
]


@router.post(INTERNAL_RUNS_PATH, status_code=status.HTTP_202_ACCEPTED)
async def start_runs(
    data: RunCommand,
    key: IdempotencyKey,
    principal: WritePrincipal,
    session: Session,
    request: Request,
) -> RunBatchReceipt:
    if principal.sub != MONOLITH_SERVICE:
        raise HTTPException(403, "Monolith service required")
    if len(request.headers.getlist(IDEMPOTENCY_HEADER)) != 1:
        raise HTTPException(422, "Send exactly one Idempotency-Key header")
    try:
        return await service.start_runs(session, principal.tenant_id, data, key)
    except service.RunKeyConflict:
        raise HTTPException(
            409, "Idempotency key already used with different catalogs"
        ) from None


@router.get(
    f"{RUNS_PATH}/{{run_id}}", responses={404: {"description": "Run not found"}}
)
async def read_run(run_id: UUID, principal: ReadPrincipal, session: Session) -> RunRead:
    run = await service.read_run(session, principal.tenant_id, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    return run
