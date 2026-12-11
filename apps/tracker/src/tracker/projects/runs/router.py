from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, status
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

from ...core.auth import CompanyPrincipal, require_company_scope
from ...core.db import get_db
from .. import PROJECTS_PATH
from . import RUNS_PATH, history, service
from .schemas import RunHistoryPage, RunRead

router = APIRouter(tags=["runs"])

ReadPrincipal = Annotated[
    CompanyPrincipal, Depends(require_company_scope(PROJECTS_READ_SCOPE))
]

WritePrincipal = Annotated[
    CompanyPrincipal, Depends(require_company_scope(RUNS_WRITE_SCOPE))
]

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
        return await service.start_runs(
            session, principal.tenant_id, principal.company_id, data, key
        )
    except service.RunKeyConflict:
        raise HTTPException(
            409, "Idempotency key already used with different catalogs"
        ) from None


@router.get(
    f"{PROJECTS_PATH}/{{project_id}}/runs",
    responses={404: {"description": "Project not found"}},
)
async def list_project_runs(
    project_id: UUID,
    principal: ReadPrincipal,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[
        str | None, Query(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9_-]+$")
    ] = None,
) -> RunHistoryPage:
    try:
        before = history.decode_cursor(cursor) if cursor is not None else None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    page = await history.list_runs(
        session, principal.tenant_id, principal.company_id, project_id, limit, before
    )
    if page is None:
        raise HTTPException(404, "Project not found")
    return page


@router.get(
    f"{RUNS_PATH}/{{run_id}}", responses={404: {"description": "Run not found"}}
)
async def read_run(run_id: UUID, principal: ReadPrincipal, session: Session) -> RunRead:
    run = await service.read_run(
        session, principal.tenant_id, principal.company_id, run_id
    )
    if run is None:
        raise HTTPException(404, "Run not found")
    return run
