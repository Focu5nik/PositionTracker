from typing import Annotated, cast
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.auth import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE
from apps.tracker_contract.projects import ProjectRead

from ..core.auth import CompanyPrincipal, require_company_scope
from ..core.db import get_db
from . import PROJECTS_PATH, service
from .repository import ProjectNotFound
from .runs.router import router as runs_router
from .schemas import ProjectCreate, ProjectPatch
from .service import ProjectAlreadyExists, ProjectVersionConflict

router = APIRouter(
    prefix=PROJECTS_PATH,
    tags=["projects"],
    responses={
        401: {"description": "Invalid or missing service token"},
        403: {"description": "Insufficient scope"},
        503: {"description": "Database unavailable"},
    },
)
ReadPrincipal = Annotated[
    CompanyPrincipal, Depends(require_company_scope(PROJECTS_READ_SCOPE))
]
WritePrincipal = Annotated[
    CompanyPrincipal, Depends(require_company_scope(PROJECTS_WRITE_SCOPE))
]
Session = Annotated[AsyncSession, Depends(get_db)]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_project(
    data: ProjectCreate,
    principal: WritePrincipal,
    session: Session,
    response: Response,
) -> ProjectRead:
    try:
        project = await service.create_project(
            session, principal.tenant_id, principal.company_id, data
        )
    except ProjectAlreadyExists:
        raise HTTPException(
            409, "A project already exists for this company and catalog"
        ) from None
    response.headers["Location"] = f"{PROJECTS_PATH}/{project.id}"
    return project


@router.get("")
async def list_projects(
    principal: ReadPrincipal, session: Session
) -> list[ProjectRead]:
    return await service.list_projects(
        session, principal.tenant_id, principal.company_id
    )


@router.get("/{project_id}", responses={404: {"description": "Project not found"}})
async def read_project(
    project_id: UUID, principal: ReadPrincipal, session: Session
) -> ProjectRead:
    return await service.read_project(
        session, principal.tenant_id, principal.company_id, project_id
    )


@router.patch(
    "/{project_id}",
    responses={
        404: {"description": "Project not found"},
        409: {"description": "Project version conflict"},
    },
)
async def update_project(
    project_id: UUID,
    patch: ProjectPatch,
    principal: WritePrincipal,
    session: Session,
) -> ProjectRead:
    return await service.update_project(
        session, principal.tenant_id, principal.company_id, project_id, patch
    )


async def project_not_found(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Project not found"})


async def project_version_conflict(request: Request, exc: Exception) -> JSONResponse:
    conflict = cast(ProjectVersionConflict, exc)
    return JSONResponse(
        status_code=409,
        content={
            "detail": "Project version conflict",
            "current_version": conflict.current_version,
        },
    )


def register_projects(app: FastAPI) -> None:
    app.include_router(router)
    app.include_router(runs_router)
    app.add_exception_handler(ProjectNotFound, project_not_found)
    app.add_exception_handler(ProjectVersionConflict, project_version_conflict)
