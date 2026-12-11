from uuid import UUID

from sqlalchemy import CTE, select

from ..models import ProjectKeyword, TrackingProject
from .models import RunLocation, TrackingRun


def report_run(tenant_id: int, company_id: int, run_id: UUID) -> CTE:
    return (
        select(
            TrackingRun.id.label("run_id"),
            TrackingRun.config_id,
            TrackingRun.status.label("report_status"),
            TrackingProject.company_id,
            TrackingProject.catalog_code,
        )
        .join(TrackingProject, TrackingProject.id == TrackingRun.project_id)
        .where(
            TrackingProject.tenant_id == tenant_id,
            TrackingProject.company_id == company_id,
            TrackingRun.id == run_id,
        )
        .cte("report_run")
    )


def report_keywords(run: CTE) -> CTE:
    return (
        select(ProjectKeyword.id.label("keyword_id"), ProjectKeyword.text)
        .select_from(run)
        .join(ProjectKeyword, ProjectKeyword.config_id == run.c.config_id)
        .cte("report_keywords")
    )


def report_locations(run: CTE) -> CTE:
    return (
        select(RunLocation.location_id, RunLocation.grid_id)
        .select_from(run)
        .join(RunLocation, RunLocation.run_id == run.c.run_id)
        .cte("report_locations")
    )
