import json
from datetime import UTC, datetime
from pathlib import Path

from .tracker_db import query

FIXTURE = json.loads(
    (
        Path(__file__).resolve().parents[2] / "fixtures" / "fake_provider_results.json"
    ).read_text(encoding="utf-8")
)
OBSERVED_AT = datetime(2026, 11, 27, 9, tzinfo=UTC)


def get_check(schema, run_id, case):
    [row] = query(
        schema,
        """SELECT job.id, point.latitude, point.longitude
        FROM check_jobs AS job
        JOIN project_keywords AS keyword ON keyword.id = job.keyword_id
        JOIN geo_points AS point USING (grid_id, row_no, col_no)
        WHERE job.run_id = :run_id AND job.location_id = :location_id
            AND keyword.text = :keyword AND job.row_no = :row AND job.col_no = :col""",
        {"run_id": run_id, **case},
    )
    return row


class RecordingProvider:
    def __init__(self, adapter, *, before_search=None):
        self.adapter = adapter
        self.before_search = before_search
        self.requests = []

    def search(self, request):
        self.requests.append(request)
        if self.before_search is not None:
            self.before_search()
        return self.adapter.search(request)


def persisted_check(schema, check_id):
    [row] = query(
        schema,
        """SELECT job.run_id, job.status, observation.check_id, observation.outcome,
            observation.rank, observation.observed_at
        FROM check_jobs AS job LEFT JOIN position_observations AS observation
            ON observation.check_id = job.id WHERE job.id = :id""",
        {"id": check_id},
    )
    return row
