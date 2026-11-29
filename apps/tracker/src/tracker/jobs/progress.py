from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import CheckJob


async def check_progress(session: AsyncSession, run_id: UUID) -> tuple[int, int]:
    result = await session.execute(
        select(
            func.count(CheckJob.id),
            func.count(CheckJob.id).filter(CheckJob.status == "SUCCEEDED"),
        ).where(CheckJob.run_id == run_id)
    )
    total, succeeded = result.one()
    return total, succeeded
