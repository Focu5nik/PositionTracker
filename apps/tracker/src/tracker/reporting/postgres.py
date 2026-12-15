from collections import defaultdict
from uuid import UUID

from sqlalchemy import CTE, SQLColumnExpression, func, literal, select, true
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from apps.tracker_contract.reporting import (
    GridCell,
    GridPoint,
    KeywordResults,
    ReportGrid,
    RunGridReport,
    RunSummary,
)

from ..grids.report_reads import report_points
from ..jobs.report_reads import report_checks
from ..projects.runs.report_reads import report_keywords, report_locations, report_run


def summarize_checks(checks: CTE) -> CTE:
    status = checks.c.status
    outcome = checks.c.outcome
    rank = checks.c.rank
    found = outcome == "FOUND"

    total = func.count()
    succeeded = func.count().filter(status == "SUCCEEDED")
    failed = func.count().filter(status == "FAILED")
    valid = func.count().filter(outcome.in_(("FOUND", "NOT_FOUND")))
    excluded = func.count().filter(outcome.in_(("NO_DATA", "AMBIGUOUS")))
    top3_hits = func.count().filter(found, rank <= 3)
    top10_hits = func.count().filter(found, rank <= 10)

    coverage_pct = func.round(literal(100) * valid / func.nullif(total, 0), 2)
    avg_found_rank = func.round(func.avg(rank).filter(found), 4)
    valid_denominator = func.nullif(valid, 0)
    top3_pct = func.round(literal(100) * top3_hits / valid_denominator, 2)
    top10_pct = func.round(literal(100) * top10_hits / valid_denominator, 2)

    return (
        select(
            total.label("total_checks"),
            succeeded.label("succeeded_checks"),
            failed.label("failed_checks"),
            valid.label("valid_checks"),
            excluded.label("data_quality_excluded"),
            coverage_pct.label("coverage_pct"),
            avg_found_rank.label("avg_found_rank"),
            top3_pct.label("top3_pct"),
            top10_pct.label("top10_pct"),
        )
        .select_from(checks)
        .cte("summary")
    )


def report_header(run: CTE) -> tuple[SQLColumnExpression[object], ...]:
    return run.c.run_id, run.c.company_id, run.c.catalog_code, run.c.report_status


def ordered_json_rows(
    rows: CTE, *order_by: SQLColumnExpression[object]
) -> SQLColumnExpression[object]:
    return (
        select(
            func.json_agg(
                aggregate_order_by(func.row_to_json(rows.table_valued()), *order_by)
            )
        )
        .select_from(rows)
        .scalar_subquery()
    )


class PostgresReportReader:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_run_summary(
        self, tenant_id: int, company_id: int, run_id: UUID
    ) -> RunSummary | None:
        run = report_run(tenant_id, company_id, run_id)
        checks = report_checks(run)
        summary = summarize_checks(checks)
        result = await self.session.execute(
            select(*report_header(run), *summary.c)
            .select_from(run)
            .join(summary, true())
        )
        row = result.mappings().one_or_none()
        return None if row is None else RunSummary.model_validate(row)

    async def get_grid(
        self, tenant_id: int, company_id: int, run_id: UUID
    ) -> RunGridReport | None:
        run = report_run(tenant_id, company_id, run_id)
        keywords = report_keywords(run)
        locations = report_locations(run)
        points = report_points(locations)
        checks = report_checks(run)
        skipped_location_id = locations.c.location_id
        skipped_locations = (
            select(
                func.array_agg(
                    aggregate_order_by(skipped_location_id, skipped_location_id)
                )
            )
            .where(locations.c.grid_id.is_(None))
            .scalar_subquery()
        )
        result = await self.session.execute(
            select(
                *report_header(run),
                ordered_json_rows(keywords, keywords.c.text.collate("C")).label(
                    "keywords"
                ),
                ordered_json_rows(
                    points, points.c.location_id, points.c.row_no, points.c.col_no
                ).label("points"),
                ordered_json_rows(checks, checks.c.row_no, checks.c.col_no).label(
                    "checks"
                ),
                skipped_locations.label("skipped_location_ids"),
            ).select_from(run)
        )
        row = result.mappings().one_or_none()
        if row is None:
            return None

        keyword_rows = row["keywords"] or []
        grids: dict[int, ReportGrid] = {}
        for point in row["points"] or []:
            location_id = point["location_id"]
            if location_id not in grids:
                grids[location_id] = ReportGrid.model_validate(
                    point | {"points": [], "keyword_results": []}
                )
            grids[location_id].points.append(GridPoint.model_validate(point))

        cells: dict[tuple[int, str], list[GridCell]] = defaultdict(list)
        for check in row["checks"] or []:
            state = "MEASURED" if check["status"] == "SUCCEEDED" else check["status"]
            cells[check["location_id"], check["keyword_id"]].append(
                GridCell.model_validate(check | {"state": state})
            )
        for location_id, grid in grids.items():
            for keyword in keyword_rows:
                keyword_id = keyword["keyword_id"]
                if results := cells.get((location_id, keyword_id)):
                    grid.keyword_results.append(
                        KeywordResults(keyword_id=UUID(keyword_id), cells=results)
                    )

        return RunGridReport.model_validate(
            {
                "run_id": row.run_id,
                "company_id": row.company_id,
                "catalog_code": row.catalog_code,
                "report_status": row.report_status,
                "keywords": keyword_rows,
                "grids": list(grids.values()),
                "skipped_location_ids": row["skipped_location_ids"] or [],
            }
        )
