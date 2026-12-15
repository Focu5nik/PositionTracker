import asyncio
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from datetime import datetime
from threading import Barrier, Event
from uuid import UUID, uuid4

import jwt
import pytest
from alembic import command as migrations
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

from apps.tracker.src.tracker.core.db import database_url
from apps.tracker.src.tracker.grids.service import GridKey, ensure_grid
from apps.tracker.src.tracker.jobs.planning.service import plan_run
from apps.tracker.src.tracker.projects import repository
from apps.tracker.src.tracker.projects.runs.finalization import finalize_one
from apps.tracker.src.tracker.projects.runs.router import RUNS_PATH
from apps.tracker_contract.auth import PROJECTS_READ_SCOPE, RUNS_WRITE_SCOPE
from apps.tracker_contract.catalog import CatalogCode
from apps.tracker_contract.runs import INTERNAL_RUNS_PATH

from .test_tracker_projects import authorization, post_project

CATALOGS = [code.value for code in CatalogCode]


@pytest.fixture
def headers(private_key_pem):
    return authorization(private_key_pem, RUNS_WRITE_SCOPE, PROJECTS_READ_SCOPE)


@pytest.fixture
def projects(database_client, project_headers, project_payload):
    return {
        code: post_project(
            database_client, project_headers, project_payload | {"catalog_code": code}
        )[0]
        for code in CATALOGS
    }


def command(catalogs=None):
    catalogs = CATALOGS if catalogs is None else catalogs
    return {
        "scheduled_at": "2026-11-26T06:00:00Z",
        "catalogs": catalogs,
        "locations": [
            {
                "location_id": location_id,
                "latitude": f"55.{location_id:06}",
                "longitude": "37.617600",
                "listings": {code: f"{code}_{location_id}" for code in catalogs},
            }
            for location_id in [101, 102, 103]
        ],
    }


def submit(client, headers, data, key="manual-1"):
    return client.post(
        INTERNAL_RUNS_PATH, json=data, headers=headers | {"Idempotency-Key": key}
    )


def get_run(client, headers, receipt):
    response = client.get(f"{RUNS_PATH}/{receipt['run_id']}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def query(schema, sql, params=None):
    _, engine, _ = schema
    with engine.begin() as connection:
        result = connection.execute(text(sql), params or {})
        return result.mappings().all() if result.returns_rows else None


def counts(schema):
    with schema[1].connect() as connection:
        return tuple(
            connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()
            for table in ("tracking_runs", "location_grids", "geo_points", "check_jobs")
        )


def run_async(coroutine):
    return asyncio.run(coroutine, loop_factory=asyncio.SelectorEventLoop)


async def plan(*run_ids):
    engine = create_async_engine(database_url(), hide_parameters=True)

    async def run_one(run_id):
        async with async_sessionmaker(engine)() as session:
            return await plan_run(session, UUID(run_id))

    try:
        return await asyncio.gather(*(run_one(run_id) for run_id in run_ids))
    finally:
        await engine.dispose()


@pytest.mark.parametrize("catalogs", [["fake_maps"], CATALOGS])
def test_accept_and_plan_independent_runs(
    database_client, projects, headers, schema, catalogs
):
    response = submit(database_client, headers, command(catalogs))
    assert response.status_code == 202, response.text
    runs = response.json()["runs"]
    assert [run["catalog_code"] for run in runs] == sorted(catalogs)
    assert {run["status"] for run in runs} == {"PENDING"}
    assert set(runs[0]) == {"run_id", "catalog_code", "config_version", "status"}
    assert counts(schema) == (len(catalogs), 3, 75, 0)
    first = runs[0]["run_id"]
    pending = get_run(database_client, headers, runs[0])
    assert (
        pending.items()
        >= {
            "status": "PENDING",
            "deadline_at": None,
            "finished_at": None,
            "check_count": 0,
            "succeeded_check_count": 0,
            "failed_check_count": 0,
            "pending_check_count": 0,
            "progress_pct": 0.0,
        }.items()
    )
    results = run_async(plan(first, first))
    assert [result.check_count for result in results] == [150, 150]
    assert {result.status for result in results} == {"RUNNING"}
    if len(runs) > 1:
        assert get_run(database_client, headers, runs[1])["status"] == "PENDING"
        assert [
            result.check_count
            for result in run_async(plan(*(run["run_id"] for run in runs[1:])))
        ] == [150, 150]
    read = get_run(database_client, headers, runs[0])
    assert read["check_count"] == 150
    assert read["started_at"] is not None
    assert counts(schema) == (len(catalogs), 3, 75, 150 * len(catalogs))
    next_command = command(catalogs)
    next_command["scheduled_at"] = "2026-11-26T07:00:00Z"
    later = submit(database_client, headers, next_command, key="slot-2").json()["runs"]
    run_async(plan(*(run["run_id"] for run in later)))
    assert {run["run_id"] for run in runs}.isdisjoint(run["run_id"] for run in later)
    assert counts(schema) == (2 * len(catalogs), 3, 75, 300 * len(catalogs))


def test_snapshot_reuse_and_key_conflict(
    database_client, projects, headers, project_headers, schema
):
    data = command()
    runs = submit(database_client, headers, data).json()["runs"]
    first = get_run(database_client, headers, runs[0])
    catalog = first["catalog_code"]
    grid_id = first["config"]["locations"][0]["grid"]["id"]
    response = database_client.patch(
        projects[catalog],
        json={"config_version": 1, "keywords": ["new"]},
        headers=project_headers,
    )
    assert response.status_code == 200
    data["catalogs"] = data["catalogs"][::-1]
    data["locations"][0]["listings"][catalog] = "replacement"
    data["scheduled_at"] = "2026-11-26T07:00:00Z"
    assert submit(database_client, headers, data).json()["runs"] == runs
    changed = submit(database_client, headers, data, "changed-card").json()["runs"]
    next_read = get_run(database_client, headers, changed[0])
    assert next_read["config_version"] == 2
    assert next_read["config"]["locations"][0]["external_place_id"] == "replacement"
    assert next_read["config"]["locations"][0]["grid"]["id"] == grid_id
    assert get_run(database_client, headers, runs[0]) == first
    data["locations"][0]["latitude"] = "56.000001"
    submit(database_client, headers, data, "changed-center").raise_for_status()
    assert counts(schema)[:3] == (9, 4, 100)
    data["locations"].append(
        {
            "location_id": 104,
            "latitude": "55.000104",
            "longitude": "37.617600",
            "listings": {code: f"{code}_104" for code in CATALOGS},
        }
    )
    submit(database_client, headers, data, "added-branch").raise_for_status()
    assert counts(schema)[:3] == (12, 5, 125)
    assert submit(database_client, headers, command(["fake_maps"])).status_code == 409


def test_missing_cards_and_independent_reporting(
    database_client, projects, headers, schema
):
    data = command()
    for location in data["locations"]:
        location["listings"].pop("fake_directory")
    data["locations"][0]["listings"].pop("fake_maps")
    runs = {
        run["catalog_code"]: run
        for run in submit(database_client, headers, data).json()["runs"]
    }
    directory = runs["fake_directory"]
    maps = runs["fake_maps"]
    results = run_async(plan(directory["run_id"], maps["run_id"]))
    assert [(row.status, row.check_count) for row in results] == [
        ("COMPLETED", 0),
        ("RUNNING", 100),
    ]
    result = get_run(database_client, headers, directory)
    assert (
        result["status"],
        result["check_count"],
        result["succeeded_check_count"],
    ) == ("COMPLETED", 0, 0)
    assert result["finished_at"] is not None
    assert (
        result.items()
        >= {
            "deadline_at": None,
            "failed_check_count": 0,
            "pending_check_count": 0,
            "progress_pct": 100.0,
        }.items()
    )
    assert result["skipped_location_ids"] == [101, 102, 103]
    assert result["config"]["locations"][0] == {
        "location_id": 101,
        "external_place_id": None,
        "grid": None,
    }
    assert get_run(database_client, headers, maps)["skipped_location_ids"] == [101]
    query(
        schema,
        "UPDATE tracking_runs SET status='FAILED' WHERE id=:id",
        {"id": runs["fake_catalog_3"]["run_id"]},
    )
    assert get_run(database_client, headers, maps)["check_count"] == 100


def test_historical_completed_run_reports_progress_without_deadline(
    database_client, projects, headers, schema
):
    data = command(["fake_maps"])
    data["locations"] = data["locations"][:1]
    [receipt] = submit(database_client, headers, data).json()["runs"]
    run_id = receipt["run_id"]
    run_async(plan(run_id))
    query(
        schema,
        "UPDATE check_jobs SET status = 'SUCCEEDED' WHERE run_id = :id",
        {"id": run_id},
    )
    with Session(schema[1]) as session:
        assert finalize_one(session)
    _, _, config = schema
    migrations.downgrade(config, "0008")
    migrations.upgrade(config, "0009")

    read = get_run(database_client, headers, receipt)
    assert (
        read.items()
        >= {
            "status": "COMPLETED",
            "deadline_at": None,
            "check_count": 50,
            "succeeded_check_count": 50,
            "failed_check_count": 0,
            "pending_check_count": 0,
            "progress_pct": 100.0,
        }.items()
    )
    assert read["finished_at"] is not None


def test_get_run_reads_one_snapshot_across_finalizer_commit(
    database_client, projects, headers, schema
):
    data = command(["fake_maps"])
    data["locations"] = data["locations"][:2]
    [receipt] = submit(database_client, headers, data).json()["runs"]
    run_id = receipt["run_id"]
    assert run_async(plan(run_id))[0].check_count == 100
    query(
        schema,
        """UPDATE check_jobs SET status = 'SUCCEEDED' WHERE id IN (
            SELECT id FROM check_jobs WHERE run_id = :id ORDER BY id LIMIT 95
        )""",
        {"id": run_id},
    )
    query(
        schema,
        """WITH retried AS (
            UPDATE check_jobs SET attempt_no = 2 WHERE id = (
                SELECT id FROM check_jobs WHERE run_id = :id AND status = 'PENDING'
                ORDER BY id LIMIT 1
            ) RETURNING id, attempt_no
        )
        INSERT INTO requested_jobs (check_id, attempt_no) SELECT id, attempt_no FROM retried""",
        {"id": run_id},
    )
    [row] = query(
        schema,
        """UPDATE tracking_runs SET deadline_at = clock_timestamp() - interval '1 second'
        WHERE id = :id RETURNING deadline_at""",
        {"id": run_id},
    )

    finalized = False
    run_and_check_selects = []

    def finalize_after_run_select(
        conn, cursor, statement, params, context, executemany
    ):
        nonlocal finalized
        if "tracking_runs" in statement or "check_jobs" in statement:
            run_and_check_selects.append(statement)
        if not finalized and "FROM tracking_runs" in statement:
            with Session(schema[1]) as session:
                finalized = finalize_one(session)
            assert finalized

    engine = database_client.app.state.sessions.kw["bind"].sync_engine
    event.listen(engine, "after_cursor_execute", finalize_after_run_select)
    try:
        before = get_run(database_client, headers, receipt)
    finally:
        event.remove(engine, "after_cursor_execute", finalize_after_run_select)
    assert finalized
    assert len(run_and_check_selects) == 1
    assert (
        before.items()
        >= {
            "status": "RUNNING",
            "finished_at": None,
            "check_count": 100,
            "succeeded_check_count": 95,
            "failed_check_count": 0,
            "pending_check_count": 5,
            "progress_pct": 95.0,
        }.items()
    )
    assert datetime.fromisoformat(before["deadline_at"]) == row.deadline_at

    after = get_run(database_client, headers, receipt)
    assert (
        after.items()
        >= {
            "status": "PARTIAL_FAILED",
            "deadline_at": before["deadline_at"],
            "check_count": 100,
            "succeeded_check_count": 95,
            "failed_check_count": 5,
            "pending_check_count": 0,
            "progress_pct": 100.0,
        }.items()
    )
    assert datetime.fromisoformat(after["finished_at"]) >= row.deadline_at


@pytest.mark.parametrize(
    "left,right,same",
    [
        (["fake_maps"], ["fake_maps"], True),
        (["fake_maps"], ["fake_directory"], False),
        (["fake_maps"], ["fake_maps", "fake_directory"], False),
    ],
)
def test_same_key_race(database_client, projects, headers, schema, left, right, same):
    barrier = Barrier(2, timeout=10)

    def call(catalogs):
        barrier.wait()
        return submit(database_client, headers, command(catalogs))

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(call, (left, right)))
    if same:
        assert [item.status_code for item in responses] == [202, 202]
        assert responses[0].json() == responses[1].json()
    else:
        assert sorted(item.status_code for item in responses) == [202, 409]
    assert counts(schema)[1:3] == (3, 75)


def test_accept_waits_for_patch(
    database_client, projects, headers, project_headers, monkeypatch
):
    locked, release, accepting = Event(), Event(), Event()
    original = repository.get_version
    lock_projects = repository.lock_company_projects

    async def pause_patch(session, project, *, load_content=True):
        if load_content:
            locked.set()
            assert await asyncio.to_thread(release.wait, 10)
        return await original(session, project, load_content=load_content)

    monkeypatch.setattr(repository, "get_version", pause_patch)

    async def signal_accept(session, tenant_id, company_id):
        accepting.set()
        return await lock_projects(session, tenant_id, company_id)

    monkeypatch.setattr(repository, "lock_company_projects", signal_accept)
    with ThreadPoolExecutor(max_workers=2) as executor:
        patch = executor.submit(
            database_client.patch,
            projects["fake_maps"],
            json={"config_version": 1, "keywords": ["new"]},
            headers=project_headers,
        )
        assert locked.wait(10)
        run = executor.submit(submit, database_client, headers, command(["fake_maps"]))
        try:
            assert accepting.wait(10)
            with pytest.raises(TimeoutError):
                run.result(timeout=0.2)
        finally:
            release.set()
        assert patch.result(timeout=10).status_code == 200
        assert run.result(timeout=10).json()["runs"][0]["config_version"] == 2


def test_grid_insert_race_reuses_complete_cells(schema):
    async def race():
        engine = create_async_engine(database_url(), hide_parameters=True)
        key = GridKey(1, 42, 101, 90_000_000, -180_000_000, 100, 7, 1)

        async def create():
            async with async_sessionmaker(engine)() as session, session.begin():
                return await ensure_grid(session, key)

        try:
            return await asyncio.gather(create(), create())
        finally:
            await engine.dispose()

    left, right = run_async(race())
    assert left == right
    assert counts(schema)[1:3] == (1, 49)


@pytest.mark.parametrize(("other_tenant", "other_company"), [(2, 42), (1, 43)])
def test_missing_project_and_owner_isolation(
    database_client,
    project_headers,
    project_payload,
    headers,
    schema,
    private_key_pem,
    other_tenant,
    other_company,
):
    project_path, _ = post_project(database_client, project_headers, project_payload)
    assert submit(database_client, headers, command()).status_code == 404
    assert counts(schema) == (0, 0, 0, 0)
    single = submit(database_client, headers, command(["fake_maps"])).json()["runs"][0]
    run_async(plan(single["run_id"]))
    other = authorization(
        private_key_pem,
        RUNS_WRITE_SCOPE,
        PROJECTS_READ_SCOPE,
        tenant_id=other_tenant,
        company_id=other_company,
    )
    assert submit(database_client, other, command(["fake_maps"])).status_code == 404
    run_path = f"{RUNS_PATH}/{single['run_id']}"
    assert get_run(database_client, headers, single)["config"]["company_id"] == 42
    for path in (
        f"{project_path}/runs",
        run_path,
        f"{run_path}/summary",
        f"{run_path}/grid",
    ):
        assert database_client.get(path, headers=headers).status_code == 200
        assert database_client.get(path, headers=other).status_code == 404


def test_abort_third_catalog_is_atomic_and_single_calls_are_independent(
    database_client, projects, headers, schema
):
    query(
        schema,
        """CREATE FUNCTION fail_maps() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM tracking_projects WHERE id=NEW.project_id AND catalog_code='fake_maps') THEN
                RAISE EXCEPTION 'simulated catalog write failure';
            END IF;
            RETURN NEW;
        END $$""",
    )
    query(
        schema,
        "CREATE TRIGGER fail_maps BEFORE INSERT ON tracking_runs FOR EACH ROW EXECUTE FUNCTION fail_maps()",
    )
    with pytest.raises(DBAPIError, match="simulated catalog write failure"):
        submit(database_client, headers, command())
    assert counts(schema) == (0, 0, 0, 0)
    for catalog in ("fake_catalog_3", "fake_directory"):
        assert (
            submit(
                database_client, headers, command([catalog]), key=catalog
            ).status_code
            == 202
        )
    with pytest.raises(DBAPIError, match="simulated catalog write failure"):
        submit(database_client, headers, command(["fake_maps"]), key="fake_maps")
    assert counts(schema) == (2, 3, 75, 0)
    query(schema, "DROP TRIGGER fail_maps ON tracking_runs")
    assert submit(database_client, headers, command()).status_code == 202


@pytest.mark.parametrize(
    "change",
    [
        {"catalogs": []},
        {"catalogs": ["fake_maps", "fake_maps"]},
        {"catalogs": ["unknown"]},
        {"locations": []},
        {"scheduled_at": "2026-11-26T06:00:00"},
        {"scheduled_at": 100},
        {"tenant_id": 1},
        {"company_id": 42},
        {"company_id": 43},
    ],
)
def test_invalid_run_command(validation_client, headers, change):
    assert submit(validation_client, headers, command() | change).status_code == 422


@pytest.mark.parametrize(
    "change",
    [
        {"latitude": 55.7},
        {"latitude": "90.000001"},
        {"longitude": "-180.000001"},
        {"longitude": "1.0000001"},
        {"listings": {"fake_directory": "wrong"}},
        {"listings": {"fake_maps": ""}},
        {"listings": {"fake_maps": "   "}},
        {"listings": {"fake_maps": "bad\x00id"}},
        {"location_id": 102},
    ],
)
def test_invalid_location(validation_client, headers, change):
    data = command(["fake_maps"])
    data["locations"][0].update(change)
    assert submit(validation_client, headers, data).status_code == 422


def test_endpoint_requires_monolith_scope_and_one_key(
    validation_client, headers, private_key_pem, rsa_key
):
    data = command()
    assert submit(validation_client, {}, data).status_code == 401
    read_only = authorization(private_key_pem, PROJECTS_READ_SCOPE)
    assert submit(validation_client, read_only, data).status_code == 403
    claims = jwt.decode(
        headers["Authorization"].split()[1], options={"verify_signature": False}
    )
    wrong = jwt.encode(
        claims | {"sub": "unrelated-service"}, rsa_key, algorithm="RS256"
    )
    assert (
        submit(
            validation_client, {"Authorization": f"Bearer {wrong}"}, data
        ).status_code
        == 403
    )
    assert (
        validation_client.post(
            INTERNAL_RUNS_PATH, json=data, headers=headers
        ).status_code
        == 422
    )
    duplicate = [*headers.items(), ("Idempotency-Key", "a"), ("Idempotency-Key", "b")]
    assert (
        validation_client.post(
            INTERNAL_RUNS_PATH, json=data, headers=duplicate
        ).status_code
        == 422
    )
    for key in ("a,b", "x" * 129):
        assert submit(validation_client, headers, data, key).status_code == 422
    retired_post = validation_client.post(
        f"/api/v1/projects/{uuid4()}/runs", headers=headers
    )
    assert retired_post.status_code == 405
    assert retired_post.headers["Allow"] == "GET"


def test_invalid_job_references(database_client, projects, headers, schema):
    runs = submit(database_client, headers, command()).json()["runs"]
    first, second = runs[:2]
    first_id = first["run_id"]
    run_async(plan(first_id))
    sample = query(
        schema,
        "SELECT id, location_id FROM check_jobs WHERE run_id = :id LIMIT 1",
        {"id": first_id},
    )[0]
    wrong_keyword = get_run(database_client, headers, second)["config"]["keywords"][0][
        "keyword_id"
    ]
    wrong_grid = next(
        row["grid"]["id"]
        for row in get_run(database_client, headers, first)["config"]["locations"]
        if row["location_id"] != sample["location_id"]
    )
    for column, value, constraint in [
        ("keyword_id", wrong_keyword, "fk_job_keyword_config"),
        ("grid_id", wrong_grid, "fk_job_run_location_grid"),
        ("row_no", 999, "fk_job_geo_point"),
    ]:
        with schema[1].begin() as conn:
            with pytest.raises(IntegrityError, match=constraint), conn.begin_nested():
                conn.execute(
                    text(f"UPDATE check_jobs SET {column} = :value WHERE id = :id"),
                    {"id": sample.id, "value": value},
                )


def test_planner_rollback_after_insert_and_retry(
    database_client, projects, headers, schema, monkeypatch
):
    from apps.tracker.src.tracker.jobs.planning import service

    run = submit(database_client, headers, command(["fake_maps"])).json()["runs"][0]
    original_count_checks = service.count_checks

    async def fail_after_insert(session, run_id):
        assert await original_count_checks(session, run_id) == 150
        raise RuntimeError("interrupted after insert")

    with monkeypatch.context() as patch:
        patch.setattr(service, "count_checks", fail_after_insert)
        with pytest.raises(RuntimeError, match="interrupted after insert"):
            run_async(plan(run["run_id"]))
    assert counts(schema)[-1] == 0
    rolled_back = get_run(database_client, headers, run)
    assert rolled_back["status"] == "PENDING"
    assert rolled_back["started_at"] is rolled_back["finished_at"] is None
    assert run_async(plan(run["run_id"]))[0].check_count == 150
    before = query(schema, "SELECT id FROM check_jobs ORDER BY id")
    assert run_async(plan(run["run_id"]))[0].check_count == 150
    assert query(schema, "SELECT id FROM check_jobs ORDER BY id") == before


def test_planner_keeps_existing_job_and_counts_complete_plan(
    database_client, projects, headers, schema
):
    run = submit(database_client, headers, command(["fake_maps"])).json()["runs"][0]
    run_id = UUID(run["run_id"])
    config = get_run(database_client, headers, run)["config"]
    location = config["locations"][0]
    existing_id = uuid4()
    query(
        schema,
        """
        INSERT INTO check_jobs (
            id, run_id, location_id, config_id, keyword_id, grid_id, row_no, col_no, status
        )
        SELECT :id, id, :location_id, config_id, :keyword_id, :grid_id, 0, 0, 'PENDING'
        FROM tracking_runs WHERE id = :run_id
        """,
        {
            "id": existing_id,
            "run_id": run_id,
            "location_id": location["location_id"],
            "keyword_id": UUID(config["keywords"][0]["keyword_id"]),
            "grid_id": UUID(location["grid"]["id"]),
        },
    )

    (result,) = run_async(plan(run["run_id"]))

    assert (result.status, result.check_count) == ("RUNNING", 150)
    assert counts(schema)[-1] == 150
    assert query(
        schema, "SELECT id FROM check_jobs WHERE id = :id", {"id": existing_id}
    ) == [{"id": existing_id}]
