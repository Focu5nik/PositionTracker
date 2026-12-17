from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic import command as migrations
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from apps.tracker.src.tracker.jobs.execution import CheckNotFound, execute_check
from apps.tracker.src.tracker.jobs.ranking import PositionOutcome
from apps.tracker.src.tracker.projects.runs import RUNS_PATH
from apps.tracker.src.tracker.providers.contract import (
    SearchItem,
    SearchResult,
)
from apps.tracker.src.tracker.providers.fake import FakeProvider
from apps.tracker.src.tracker.providers.router import ProviderRouter
from apps.tracker_contract.auth import PROJECTS_READ_SCOPE, RUNS_WRITE_SCOPE

from .helpers.observations import (
    FIXTURE,
    OBSERVED_AT,
    RecordingProvider,
    get_check,
    persisted_check,
)
from .helpers.tracker import authorization, command, post_project, submit
from .helpers.tracker_db import plan, query, run_async


@pytest.fixture
def planned_demo(database_client, project_headers, project_payload, private_key_pem):
    catalogs = ["fake_maps", "yandex_maps", "2gis_maps"]
    projects = {
        catalog: post_project(
            database_client,
            project_headers,
            project_payload
            | {
                "catalog_code": catalog,
                "keywords": FIXTURE["project"]["keywords"],
            },
        )[0]
        for catalog in catalogs
    }
    headers = authorization(private_key_pem, RUNS_WRITE_SCOPE, PROJECTS_READ_SCOPE)
    payload = command(catalogs)
    for location in payload["locations"]:
        location["listings"]["fake_maps"] = f"fake_place_{location['location_id']}"
    response = submit(database_client, headers, payload)
    assert response.status_code == 202, response.text
    runs = {row["catalog_code"]: row["run_id"] for row in response.json()["runs"]}
    assert [row.check_count for row in run_async(plan(*runs.values()))] == [150] * 3
    return projects, headers, payload, runs


@pytest.fixture
def maps_check(
    schema, database_client, project_headers, project_payload, private_key_pem
):
    case = FIXTURE["cases"][0]
    post_project(
        database_client,
        project_headers,
        project_payload
        | {"keywords": [case["keyword"]], "grid": {"size": 3, "radius_m": 1000}},
    )
    payload = command(["fake_maps"])
    payload["locations"] = payload["locations"][:1]
    payload["locations"][0]["listings"]["fake_maps"] = "fake_place_101"
    headers = authorization(private_key_pem, RUNS_WRITE_SCOPE)
    response = submit(database_client, headers, payload)
    assert response.status_code == 202, response.text
    run_id = response.json()["runs"][0]["run_id"]
    assert run_async(plan(run_id))[0].check_count == 9
    return run_id, get_check(schema, run_id, FIXTURE["cases"][0]).id


def execute(schema, *check_ids, provider, top_n=FIXTURE["top_n"], attempt_no=1):
    with Session(schema[1]) as session:

        def assert_outside_transaction():
            assert not session.in_transaction()

        adapter = RecordingProvider(provider, before_search=assert_outside_transaction)
        return [
            execute_check(session, check_id, attempt_no, adapter, top_n=top_n)
            for check_id in check_ids
        ]


@pytest.mark.integration(reuse_schema=True)
def test_executes_fixture_checks_and_reports_partial_statistics(
    database_client, schema, planned_demo
):
    _, headers, _, runs = planned_demo
    run_id = runs["fake_maps"]
    cases = FIXTURE["cases"]
    jobs = [get_check(schema, run_id, case) for case in cases]
    provider = RecordingProvider(FakeProvider(clock=lambda: OBSERVED_AT))
    observations = execute(schema, *(job.id for job in jobs), provider=provider)
    assert len(observations) == len(cases) == len(provider.requests)
    for job, case, observation, request in zip(
        jobs, cases, observations, provider.requests
    ):
        assert request.top_n == FIXTURE["top_n"]
        assert (request.latitude, request.longitude) == (job.latitude, job.longitude)
        assert observation.check_id == job.id
        assert observation.result_version == 1
        assert observation.source_method == "fake_fixture"
        assert observation.observed_at == OBSERVED_AT
        assert {"outcome": observation.outcome, "rank": observation.rank} == case[
            "expected"
        ]
        row = persisted_check(schema, job.id)
        assert row.run_id == UUID(run_id)
        assert (row.status, row.outcome, row.rank) == (
            "SUCCEEDED",
            observation.outcome,
            observation.rank,
        )

    response = database_client.get(f"{RUNS_PATH}/{run_id}/summary", headers=headers)
    assert response.status_code == 200, response.text
    expected = FIXTURE["expected_summary"]["explicit_cases"] | {
        "total_checks": 150,
        "coverage_pct": 4.67,
        "report_status": "RUNNING",
    }
    assert response.json().items() >= expected.items()


@pytest.mark.integration(reuse_schema=True)
def test_demo_report_matches_golden_fixture(database_client, schema, planned_demo):
    _, headers, _, runs = planned_demo
    run_id = runs["fake_maps"]
    jobs = query(schema, "SELECT id FROM check_jobs WHERE run_id = :id", {"id": run_id})
    check_ids = [job.id for job in jobs]
    execute(schema, *check_ids, check_ids[0], provider=FakeProvider())
    response = database_client.get(f"{RUNS_PATH}/{run_id}/summary", headers=headers)
    assert response.status_code == 200, response.text
    summary = response.json()
    assert summary["report_status"] == "RUNNING"
    assert summary.items() >= FIXTURE["expected_summary"]["demo_run"].items()


@pytest.mark.integration(reuse_schema=True)
def test_execution_uses_supplied_search_window(schema, maps_check):
    class StubProvider:
        def search(self, request):
            assert request.top_n == 1
            return SearchResult(
                (SearchItem(request.target_place_id, 1),), 1, OBSERVED_AT, "stub"
            )

    _, check_id = maps_check
    [observation] = execute(schema, check_id, provider=StubProvider(), top_n=1)
    assert (observation.outcome, observation.rank) == ("FOUND", 1)


@pytest.mark.integration(reuse_schema=True)
def test_router_uses_pinned_inputs_and_fails_stubs_without_retry(
    database_client, project_headers, schema, planned_demo, monkeypatch
):
    monkeypatch.delenv("TRACKER_YANDEX_MAPS_ENABLED", raising=False)
    projects, headers, payload, runs = planned_demo
    check_id = get_check(schema, runs["fake_maps"], FIXTURE["cases"][0]).id
    response = database_client.patch(
        projects["fake_maps"],
        json={"config_version": 1, "keywords": ["new keyword"]},
        headers=project_headers,
    )
    assert response.status_code == 200, response.text
    payload["locations"][0]["listings"]["fake_maps"] = "replacement"
    assert submit(database_client, headers, payload, "replacement").status_code == 202

    provider = RecordingProvider(ProviderRouter())
    other_checks = [
        get_check(schema, runs[catalog], FIXTURE["cases"][0]).id
        for catalog in ("yandex_maps", "2gis_maps")
    ]
    observations = execute(schema, check_id, *other_checks, provider=provider)
    assert observations[0].rank == 2
    assert observations[1:] == [None, None]
    assert execute(schema, *other_checks, provider=provider) == [None, None]
    for other_id in other_checks:
        row = persisted_check(schema, other_id)
        assert (row.status, row.check_id) == ("FAILED", None)
        [failure] = query(
            schema,
            """SELECT job.failure_code, request.error_code, request.attempt_no
            FROM check_jobs job JOIN requested_jobs request ON job.id = request.check_id
            WHERE job.id = :id""",
            {"id": other_id},
        )
        assert failure.failure_code == failure.error_code == "PROVIDER_NOT_IMPLEMENTED"
        assert failure.attempt_no == 1
    assert [request.target_place_id for request in provider.requests] == [
        "fake_place_101",
        "yandex_maps_101",
        "2gis_maps_101",
    ]
    assert [request.keyword for request in provider.requests] == [
        FIXTURE["cases"][0]["keyword"]
    ] * 3
    assert [request.catalog_code for request in provider.requests] == [
        "fake_maps",
        "yandex_maps",
        "2gis_maps",
    ]


@pytest.mark.migration
def test_provider_codes_round_trip_with_running_checks(schema, planned_demo):
    _, _, _, runs = planned_demo
    config = schema[2]
    codes = {
        "fake_maps": "fake_maps",
        "yandex_maps": "fake_directory",
        "2gis_maps": "fake_catalog_3",
    }

    def check_routes(legacy, delivery):
        rows = query(
            schema,
            """SELECT DISTINCT run.id, project.catalog_code, request.attempt_no,
                      request.delivery_no, request.published_at IS NULL AS queued
            FROM tracking_runs run JOIN tracking_projects project ON run.project_id = project.id
            JOIN check_jobs job ON job.run_id = run.id
            JOIN requested_jobs request ON request.check_id = job.id""",
        )
        assert {tuple(row.values()) for row in rows} == {
            (
                UUID(run_id),
                codes[code] if legacy else code,
                1,
                1 if code == "fake_maps" else delivery,
                code != "fake_maps",
            )
            for code, run_id in runs.items()
        }

    query(schema, "UPDATE requested_jobs SET published_at = now()")
    migrations.downgrade(config, "0011")
    check_routes(True, 2)
    query(schema, "UPDATE requested_jobs SET published_at = now()")
    migrations.upgrade(config, "head")
    check_routes(False, 3)
    migrations.downgrade(config, "0008")
    migrations.upgrade(config, "head")
    assert (
        len(query(schema, "SELECT id FROM tracking_runs WHERE deadline_at IS NOT NULL"))
        == 3
    )


@pytest.mark.integration(reuse_schema=True)
def test_temporary_failure_leaves_pending_then_retry_and_repeat_succeed(
    schema, maps_check
):
    _, check_id = maps_check
    failing = RecordingProvider(FakeProvider(temporary_failure_case="found_rank_2"))
    with pytest.raises(CheckNotFound):
        execute(schema, uuid4(), provider=failing)
    assert not failing.requests
    assert execute(schema, check_id, provider=failing) == [None]
    row = persisted_check(schema, check_id)
    assert (row.status, row.check_id) == ("PENDING", None)

    provider = RecordingProvider(FakeProvider(clock=lambda: OBSERVED_AT))
    query(schema, "UPDATE requested_jobs SET available_at = now() WHERE attempt_no = 2")
    first, repeated = execute(
        schema, check_id, check_id, provider=provider, attempt_no=2
    )
    assert len(provider.requests) == 1
    assert first.check_id == repeated.check_id == check_id
    assert first.rank == repeated.rank == 2
    assert first.observed_at == repeated.observed_at == OBSERVED_AT


@pytest.mark.integration
@pytest.mark.race
def test_concurrent_stub_deliveries_fail_once(schema, planned_demo):
    _, _, _, runs = planned_demo
    check_id = get_check(schema, runs["2gis_maps"], FIXTURE["cases"][0]).id
    ready = Barrier(2, timeout=8)

    def deliver():
        provider = RecordingProvider(ProviderRouter(), before_search=ready.wait)
        return execute(schema, check_id, provider=provider)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(deliver) for _ in range(2)]
        assert [future.result(timeout=15) for future in futures] == [[None], [None]]
    row = persisted_check(schema, check_id)
    assert (row.status, row.check_id) == ("FAILED", None)
    [attempt] = query(
        schema,
        "SELECT attempt_no, error_code FROM requested_jobs WHERE check_id = :id",
        {"id": check_id},
    )
    assert tuple(attempt.values()) == (1, "PROVIDER_NOT_IMPLEMENTED")


@pytest.mark.integration
@pytest.mark.race
def test_concurrent_execution_returns_one_canonical_observation(schema, maps_check):
    _, check_id = maps_check
    ready = Barrier(2)

    def finish(offset):
        provider = RecordingProvider(
            FakeProvider(clock=lambda: OBSERVED_AT + timedelta(seconds=offset)),
            before_search=lambda: ready.wait(timeout=8),
        )
        [result] = execute(schema, check_id, provider=provider)
        assert len(provider.requests) == 1
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(finish, offset) for offset in (1, 2)]
        first, second = [future.result(timeout=15) for future in futures]
    row = persisted_check(schema, check_id)
    assert row.status == "SUCCEEDED"
    assert row.check_id == first.check_id == second.check_id == check_id
    assert row.observed_at == first.observed_at == second.observed_at


@pytest.mark.integration(reuse_schema=True)
@pytest.mark.parametrize(
    "outcome,rank", [("FOUND", None), ("FOUND", 0), ("NO_DATA", 1)]
)
def test_database_rejects_inconsistent_rank(schema, maps_check, outcome, rank):
    _, check_id = maps_check
    with pytest.raises(IntegrityError, match="ck_position_observation_outcome_rank"):
        query(
            schema,
            """INSERT INTO position_observations
            (check_id, outcome, rank, observed_at, source_method)
            VALUES (:check_id, :outcome, :rank, :observed_at, 'test')
        """,
            dict(
                check_id=check_id, outcome=outcome, rank=rank, observed_at=OBSERVED_AT
            ),
        )


@pytest.mark.migration
def test_observation_migration_round_trip_on_populated_v07(schema, maps_check):
    _, check_id = maps_check
    _, engine, config = schema
    migrations.downgrade(config, "0004")
    [job] = query(
        schema, "SELECT status FROM check_jobs WHERE id = :id", {"id": check_id}
    )
    assert job.status == "PENDING"
    with pytest.raises(IntegrityError, match="ck_job_status"):
        query(
            schema,
            "UPDATE check_jobs SET status = 'SUCCEEDED' WHERE id = :id",
            {"id": check_id},
        )
    migrations.upgrade(config, "head")
    assert persisted_check(schema, check_id).status == "PENDING"
    columns = inspect(engine).get_columns("position_observations")
    assert "run_id" not in {column["name"] for column in columns}
    migrations.check(config)
    [observation] = execute(schema, check_id, provider=FakeProvider())
    assert observation.outcome == PositionOutcome.FOUND
    with pytest.raises(DBAPIError, match="v0.8 downgrade requires no observations"):
        migrations.downgrade(config, "0004")
    [revision] = query(schema, "SELECT version_num FROM alembic_version")
    assert (
        revision.version_num == ScriptDirectory.from_config(config).get_current_head()
    )
    assert persisted_check(schema, check_id).status == "SUCCEEDED"


@pytest.mark.migration
def test_observation_run_column_round_trip_preserves_existing_results(
    schema, maps_check
):
    run_id, check_id = maps_check
    _, _, config = schema
    [original] = execute(
        schema, check_id, provider=FakeProvider(clock=lambda: OBSERVED_AT)
    )

    migrations.downgrade(config, "0005")
    [legacy] = query(
        schema,
        "SELECT run_id FROM position_observations WHERE check_id = :id",
        {"id": check_id},
    )
    assert legacy.run_id == UUID(run_id)

    migrations.upgrade(config, "head")
    [restored] = execute(schema, check_id, provider=FakeProvider())
    assert restored.check_id == original.check_id == check_id
    assert (restored.outcome, restored.rank, restored.observed_at) == (
        original.outcome,
        original.rank,
        original.observed_at,
    )
    assert persisted_check(schema, check_id).run_id == UUID(run_id)
