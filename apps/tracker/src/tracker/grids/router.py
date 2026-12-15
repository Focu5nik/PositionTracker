from fastapi import APIRouter, Depends

from apps.tracker_contract.auth import PROJECTS_READ_SCOPE

from ..core.auth import require_scope
from .geometry import build_grid
from .schemas import GridPreviewRequest, GridPreviewResponse

router = APIRouter(prefix="/api/v1/grids", tags=["grids"])


@router.post(
    "/preview",
    dependencies=[Depends(require_scope(PROJECTS_READ_SCOPE))],
    responses={
        401: {"description": "Invalid or missing service token"},
        403: {"description": "Insufficient scope"},
    },
)
async def preview_grid(data: GridPreviewRequest) -> GridPreviewResponse:
    return GridPreviewResponse(
        points=build_grid(data.center_lat, data.center_lon, data.size, data.radius_m)
    )
