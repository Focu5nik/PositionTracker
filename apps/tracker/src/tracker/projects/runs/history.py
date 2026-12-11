from base64 import b64decode, urlsafe_b64encode
from datetime import datetime
from uuid import UUID

from sqlalchemy import select, true, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import TrackingProject
from .models import TrackingRun
from .schemas import RunHistoryItem, RunHistoryPage

type HistoryPosition = tuple[datetime, UUID]


def encode_cursor(item: RunHistoryItem) -> str:
    position = f"{item.accepted_at.isoformat()}/{item.run_id}"
    return urlsafe_b64encode(position.encode("ascii")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> HistoryPosition:
    try:
        data = b64decode(
            cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True
        )
        timestamp, run_id = data.decode("ascii").split("/", 1)
        accepted_at = datetime.fromisoformat(timestamp)
        if accepted_at.utcoffset() is None:
            raise ValueError
        return accepted_at, UUID(run_id)
    except ValueError:
        raise ValueError("Invalid run history cursor") from None


async def list_runs(
    session: AsyncSession,
    tenant_id: int,
    company_id: int,
    project_id: UUID,
    limit: int,
    before: HistoryPosition | None,
) -> RunHistoryPage | None:
    page = (
        select(
            TrackingRun.id.label("run_id"), TrackingRun.accepted_at, TrackingRun.status
        )
        .where(TrackingRun.project_id == TrackingProject.id)
        .order_by(TrackingRun.accepted_at.desc(), TrackingRun.id.desc())
        .limit(limit + 1)
        .correlate(TrackingProject)
    )
    if before is not None:
        page = page.where(tuple_(TrackingRun.accepted_at, TrackingRun.id) < before)
    runs = page.lateral("run_history")
    result = await session.execute(
        select(
            TrackingProject.company_id, runs.c.run_id, runs.c.accepted_at, runs.c.status
        )
        .select_from(TrackingProject)
        .outerjoin(runs, true())
        .where(
            TrackingProject.id == project_id,
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
        )
        .order_by(runs.c.accepted_at.desc(), runs.c.run_id.desc())
    )
    rows = result.mappings().all()
    if not rows:
        return None
    items = [
        RunHistoryItem.model_validate(row)
        for row in rows[:limit]
        if row.run_id is not None
    ]
    return RunHistoryPage(
        project_id=project_id,
        company_id=rows[0].company_id,
        items=items,
        next_cursor=encode_cursor(items[-1]) if len(rows) > limit else None,
    )
