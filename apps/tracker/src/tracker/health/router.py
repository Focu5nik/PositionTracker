from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, TimeoutError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.db import get_db

router = APIRouter(prefix="/health")


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "live"}


async def check_database(session: AsyncSession) -> None:
    await session.execute(text("SELECT 1"))


@router.get("/ready", responses={503: {"description": "Database unavailable"}})
async def ready(
    response: Response, session: Annotated[AsyncSession, Depends(get_db)]
) -> dict[str, str]:
    try:
        await check_database(session)
    except OperationalError, TimeoutError:
        response.status_code = 503
        return {"status": "unavailable"}
    return {"status": "ready"}
