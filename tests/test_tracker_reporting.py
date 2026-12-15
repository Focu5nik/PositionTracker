from collections import Counter
from uuid import uuid4

import pytest
from alembic import command as migrations
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from apps.tracker.src.tracker.projects import PROJECTS_PATH
from apps.tracker.src.tracker.projects.runs import RUNS_PATH
from apps.tracker.src.tracker.projects.runs.finalization import finalize_one
from apps.tracker_contract.auth import (
    PROJECTS_READ_SCOPE,
    PROJECTS_WRITE_SCOPE,
    RUNS_WRITE_SCOPE,
)

from .test_tracker_projects import authorization, post_project
from .test_tracker_runs import command, plan, query, run_async, submit


@pytest.fixture
def project(database_client, project_headers, project_payload):
    return post_project(database_client, project_headers, project_payload)[1]


@pytest.fixture
def headers(private_key_pem):
    return authorization(private_key_pem, RUNS_WRITE_SCOPE, PROJECTS_READ_SCOPE)


def start(client, headers, key, *, locations=None):
    data = command(["fake_maps"])
    if locations is not None:
        data["locations"] = locations
    response = submit(client, headers, data, key)
    assert response.status_code == 202, response.text
    return response.json()["runs"][0]["run_id"]


def read(client, headers, path, **params):
    response = client.get(path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def report(client, headers, run_id, part):
    return read(client, headers, f"{RUNS_PATH}/{run_id}/{part}")


def cells(grid):
    return [cell for group in grid["keyword_results"] for cell in group["cells"]]


def test_project_history_keyset(database_client, schema, project, headers):
    path = f"{PROJECTS_PATH}/{project['id']}/runs"
    assert read(database_client, headers, path) == {
        "project_id": project["id"],
        "company_id": 42,
        "items": [],
        "next_cursor": None,
    }
    run_ids = [start(database_client, headers, f"history-{i}") for i in range(4)]
    query(
        schema, "UPDATE tracking_runs SET accepted_at = '2026-01-01T10:00:00.123456Z'"
    )
    first = read(database_client, headers, path, limit=2)
    expected_order = sorted(run_ids, reverse=True)
    assert [item["run_id"] for item in first["items"]] == expected_order[:2]
    assert all(item["status"] == "PENDING" for item in first["items"])
    assert first["next_cursor"]

    newest = start(database_client, headers, "history-new")
    second = read(database_client, headers, path, limit=2, cursor=first["next_cursor"])
    assert [item["run_id"] for item in second["items"]] == expected_order[2:]
    assert second["next_cursor"] is None
    refreshed = read(database_client, headers, path)
    assert [item["run_id"] for item in refreshed["items"]] == [newest, *expected_order]
    for params in ({"limit": 0}, {"limit": 101}, {"cursor": "bad"}, {"cursor": ""}):
        assert (
            database_client.get(path, params=params, headers=headers).status_code == 422
        )


def test_report_resources_enforce_tenant_and_read_scope(
    database_client, project, headers, private_key_pem
):
    run_id = start(database_client, headers, "permissions")
    other_tenant = authorization(private_key_pem, PROJECTS_READ_SCOPE, tenant_id=2)
    write_only = authorization(private_key_pem, RUNS_WRITE_SCOPE)
    routes = (
        f"{PROJECTS_PATH}/{{id}}/runs",
        f"{RUNS_PATH}/{{id}}/summary",
        f"{RUNS_PATH}/{{id}}/grid",
    )
    for route, resource in zip(routes, (project["id"], run_id, run_id), strict=True):
        path = route.format(id=resource)
        foreign = database_client.get(path, headers=other_tenant)
        missing = database_client.get(route.format(id=uuid4()), headers=headers)
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json()
        assert database_client.get(path).status_code == 401
        assert database_client.get(path, headers=write_only).status_code == 403


def test_grid_uses_pinned_version_and_only_its_run_checks(
    database_client, schema, project, headers, project_headers
):
    locations = command(["fake_maps"])["locations"][:2]
    locations[1]["listings"] = {}
    first = start(database_client, headers, "first", locations=locations)
    pending = report(database_client, headers, first, "grid")
    assert pending["report_status"] == "PENDING"
    assert pending["skipped_location_ids"] == [102]
    [original_grid] = pending["grids"]
    assert len(original_grid["points"]) == 25
    assert original_grid["keyword_results"] == []
    assert report(database_client, headers, first, "summary")["coverage_pct"] is None

    response = database_client.patch(
        f"{PROJECTS_PATH}/{project['id']}",
        json={"config_version": project["config_version"], "keywords": ["новая фраза"]},
        headers=project_headers,
    )
    assert response.status_code == 200, response.text
    second = start(database_client, headers, "second", locations=locations)
    run_async(plan(first, second))
    save_fixture_observations(schema, first, 1, "FOUND", 4)
    save_fixture_observations(schema, second, 1, "NOT_FOUND", None)

    old = report(database_client, headers, first, "grid")
    new = report(database_client, headers, second, "grid")
    assert old["keywords"] == pending["keywords"]
    assert [row["text"] for row in new["keywords"]] == ["новая фраза"]
    [old_grid], [new_grid] = old["grids"], new["grids"]
    assert old_grid["grid_id"] == new_grid["grid_id"] == original_grid["grid_id"]
    assert old_grid["points"] == new_grid["points"] == original_grid["points"]
    for grid, outcome, rank, pending_count in (
        (old_grid, "FOUND", 4, 49),
        (new_grid, "NOT_FOUND", None, 24),
    ):
        assert Counter(cell["state"] for cell in cells(grid)) == {
            "PENDING": pending_count,
            "MEASURED": 1,
        }
        [measured] = [cell for cell in cells(grid) if cell["state"] == "MEASURED"]
        assert (measured["outcome"], measured["rank"]) == (outcome, rank)
        assert all(
            cell["outcome"] is None and cell["rank"] is None
            for cell in cells(grid)
            if cell["state"] == "PENDING"
        )


def save_fixture_observations(schema, run_id, count, outcome, rank):
    query(
        schema,
        """
        WITH measured AS (
            UPDATE check_jobs SET status = 'SUCCEEDED' WHERE id IN (
                SELECT id FROM check_jobs WHERE run_id = :run AND status = 'PENDING'
                ORDER BY location_id, keyword_id, row_no, col_no LIMIT :count
            ) RETURNING id
        )
        INSERT INTO position_observations (check_id, outcome, rank, observed_at, source_method)
        SELECT id, :outcome, :rank, now(), 'test' FROM measured
    """,
        dict(run=run_id, count=count, outcome=outcome, rank=rank),
    )


def test_empty_completed_run(database_client, project, headers):
    locations = command(["fake_maps"])["locations"][:1]
    locations[0]["listings"] = {}
    run_id = start(database_client, headers, "empty", locations=locations)
    run_async(plan(run_id))
    summary = report(database_client, headers, run_id, "summary")
    grid = report(database_client, headers, run_id, "grid")
    assert summary["report_status"] == grid["report_status"] == "COMPLETED"
    assert summary["total_checks"] == 0
    for metric in ("coverage_pct", "avg_found_rank", "top3_pct", "top10_pct"):
        assert summary[metric] is None
    assert grid["grids"] == []
    assert grid["skipped_location_ids"] == [101]


@pytest.mark.parametrize("outcome", ["NOT_FOUND", "NO_DATA", "AMBIGUOUS"])
def test_report_with_no_found_position(
    database_client, schema, project, headers, outcome
):
    locations = command(["fake_maps"])["locations"][:1]
    run_id = start(database_client, headers, "no-position", locations=locations)
    run_async(plan(run_id))
    save_fixture_observations(schema, run_id, 50, outcome, None)
    with Session(schema[1]) as session:
        assert finalize_one(session)
    summary = report(database_client, headers, run_id, "summary")
    valid = outcome == "NOT_FOUND"
    assert summary["report_status"] == "COMPLETED"
    assert summary["succeeded_checks"] == summary["total_checks"] == 50
    assert summary["coverage_pct"] == (100 if valid else 0)
    assert summary["valid_checks"] == (50 if valid else 0)
    assert summary["data_quality_excluded"] == (0 if valid else 50)
    assert summary["avg_found_rank"] is None
    assert summary["top3_pct"] == summary["top10_pct"] == (0 if valid else None)
    grid = report(database_client, headers, run_id, "grid")["grids"][0]
    assert {(cell["state"], cell["outcome"], cell["rank"]) for cell in cells(grid)} == {
        ("MEASURED", outcome, None),
    }


@pytest.mark.parametrize("part", ["summary", "grid"])
def test_report_snapshot_across_finalizer_commit(
    database_client, schema, project, headers, part
):
    locations = command(["fake_maps"])["locations"][:2]
    run_id = start(database_client, headers, "deadline", locations=locations)
    assert run_async(plan(run_id))[0].check_count == 100
    save_fixture_observations(schema, run_id, 95, "FOUND", 4)
    query(
        schema,
        "UPDATE tracking_runs SET deadline_at = clock_timestamp() - interval '1 second'",
    )

    report_queries = []

    def finalize_after_select(conn, cursor, statement, params, context, executemany):
        report_queries.append(statement)
        if len(report_queries) == 1:
            assert "WITH report_run AS" in statement
            with Session(schema[1]) as session:
                assert finalize_one(session)

    engine = database_client.app.state.sessions.kw["bind"].sync_engine
    event.listen(engine, "after_cursor_execute", finalize_after_select)
    try:
        before = report(database_client, headers, run_id, part)
    finally:
        event.remove(engine, "after_cursor_execute", finalize_after_select)
    assert len(report_queries) == 1
    after = report(database_client, headers, run_id, part)
    assert (before["report_status"], after["report_status"]) == (
        "RUNNING",
        "PARTIAL_FAILED",
    )
    if part == "summary":
        assert before["coverage_pct"] == after["coverage_pct"] == 95
        assert before["succeeded_checks"] == after["succeeded_checks"] == 95
        assert (before["failed_checks"], after["failed_checks"]) == (0, 5)
    else:

        def outcomes(payload):
            return Counter(
                (cell["state"], cell["outcome"], cell["rank"])
                for grid in payload["grids"]
                for cell in cells(grid)
            )

        assert outcomes(before) == {
            ("MEASURED", "FOUND", 4): 95,
            ("PENDING", None, None): 5,
        }
        assert outcomes(after) == {
            ("MEASURED", "FOUND", 4): 95,
            ("FAILED", None, None): 5,
        }


def test_run_history_index_round_trip_with_data(
    database_client, schema, project, headers
):
    run_id = start(database_client, headers, "migration")
    _, engine, config = schema
    index_name = "ix_run_project_history"
    before = read(database_client, headers, f"{PROJECTS_PATH}/{project['id']}/runs")
    migrations.downgrade(config, "0009")
    assert index_name not in {
        index["name"] for index in inspect(engine).get_indexes("tracking_runs")
    }
    [row] = query(schema, "SELECT id FROM tracking_runs")
    assert str(row.id) == run_id
    migrations.upgrade(config, "head")
    indexes = {
        index["name"]: index for index in inspect(engine).get_indexes("tracking_runs")
    }
    assert indexes[index_name]["column_names"] == ["project_id", "accepted_at", "id"]
    assert indexes[index_name]["column_sorting"] == {
        "accepted_at": ("desc",),
        "id": ("desc",),
    }
    assert (
        read(database_client, headers, f"{PROJECTS_PATH}/{project['id']}/runs")
        == before
    )
    migrations.check(config)


def test_observation_tenant_round_trip_uses_project_owner(
    database_client, schema, project, project_payload, headers, private_key_pem
):
    other_headers = authorization(
        private_key_pem,
        PROJECTS_READ_SCOPE,
        PROJECTS_WRITE_SCOPE,
        RUNS_WRITE_SCOPE,
        tenant_id=2,
    )
    post_project(database_client, other_headers, project_payload)
    first = start(database_client, headers, "normalize-tenant")
    second = start(database_client, other_headers, "normalize-tenant")
    run_async(plan(first, second))
    save_fixture_observations(schema, first, 1, "FOUND", 4)
    save_fixture_observations(schema, second, 1, "FOUND", 7)

    _, engine, config = schema
    migrations.downgrade(config, "0010")
    restored = query(
        schema,
        """
        SELECT job.run_id, observation.tenant_id, observation.rank
        FROM position_observations AS observation JOIN check_jobs AS job ON job.id = observation.check_id
    """,
    )
    assert {str(row.run_id): (row.tenant_id, row.rank) for row in restored} == {
        first: (1, 4),
        second: (2, 7),
    }
    query(schema, "UPDATE position_observations SET tenant_id = 2 WHERE tenant_id = 1")
    migrations.upgrade(config, "head")
    assert "tenant_id" not in {
        column["name"]
        for column in inspect(engine).get_columns("position_observations")
    }

    for run_id, owner, other, rank in (
        (first, headers, other_headers, 4),
        (second, other_headers, headers, 7),
    ):
        summary = report(database_client, owner, run_id, "summary")
        assert summary["valid_checks"] == 1
        assert summary["avg_found_rank"] == rank
        response = database_client.get(f"{RUNS_PATH}/{run_id}/summary", headers=other)
        assert response.status_code == 404
    migrations.check(config)
