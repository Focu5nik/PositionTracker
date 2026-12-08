from sqlalchemy import CTE, select

from .models import CheckJob, PositionObservation


def report_checks(run: CTE) -> CTE:
    return (
        select(
            CheckJob.location_id,
            CheckJob.keyword_id,
            CheckJob.row_no,
            CheckJob.col_no,
            CheckJob.status,
            PositionObservation.outcome,
            PositionObservation.rank,
        )
        .select_from(run)
        .join(CheckJob, CheckJob.run_id == run.c.run_id)
        .outerjoin(
            PositionObservation,
            PositionObservation.check_id == CheckJob.id,
        )
        .cte("report_checks")
    )
