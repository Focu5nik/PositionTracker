import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Event
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError

from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker.src.tracker.main import create_app
from apps.tracker.src.tracker.projects import PROJECTS_PATH
from apps.tracker.src.tracker.projects import repository as projects
from apps.tracker.src.tracker.projects.runs.router import RUNS_PATH
from apps.tracker_contract import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE


@pytest.fixture
def auth(private_key_pem):
    def headers(*scopes, tenant_id=1):
        token = issue_tracker_token(
            tenant_id=tenant_id, scopes=list(scopes), private_key_pem=private_key_pem
        )
        return {"Authorization": f"Bearer {token}"}

    return headers


@pytest.fixture
def headers(auth):
    return auth(PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE)


@pytest.fixture
def project_path(database_client, headers):
    result = database_client.post(
        PROJECTS_PATH,
        headers=headers,
        json={
            "company_id": 42,
            "location_ids": [102, 101],
            "keywords": ["  Зёрна  кофе ", "эспрессо"],
            "platforms": ["fake_maps"],
            "grid": {"size": 5, "radius_m": 100},
        },
    )
    assert result.status_code == 201, result.text
    return result.headers["Location"]


def row_count(schema):
    name, engine, _ = schema
    with engine.connect() as connection:
        return connection.execute(
            text(f"SELECT count(*) FROM {name}.tracking_runs")
        ).scalar_one()


def test_run_authentication_and_scopes(public_key_pem, tracker_db_env, auth):
    with TestClient(create_app(public_key_pem=public_key_pem)) as client:
        start = f"{PROJECTS_PATH}/{uuid4()}/runs"
        read = f"{RUNS_PATH}/{uuid4()}"
        key = {"Idempotency-Key": "request-1"}
        assert client.post(start, headers=key).status_code == 401
        assert client.get(read).status_code == 401
        assert (
            client.post(start, headers=key | auth(PROJECTS_READ_SCOPE)).status_code
            == 403
        )
        assert client.get(read, headers=auth(PROJECTS_WRITE_SCOPE)).status_code == 403


@pytest.mark.parametrize(
    ("key_headers", "body"),
    [
        ([], b""),
        ([("Idempotency-Key", "")], b""),
        ([("Idempotency-Key", "a" * 129)], b""),
        ([("Idempotency-Key", "with space")], b""),
        ([("Idempotency-Key", "a"), ("Idempotency-Key", "b")], b""),
        ([("Idempotency-Key", "valid")], b'{"config_version": 1}'),
        ([("Idempotency-Key", "valid")], b'{"tenant_id": 2}'),
        ([("Idempotency-Key", "valid")], b"{}"),
        ([("Idempotency-Key", "valid")], b"null"),
    ],
)
def test_invalid_run_request(
    public_key_pem, tracker_db_env, headers, key_headers, body
):
    with TestClient(create_app(public_key_pem=public_key_pem)) as client:
        response = client.post(
            f"{PROJECTS_PATH}/{uuid4()}/runs",
            headers=list(headers.items()) + key_headers,
            content=body,
        )
    assert response.status_code == 422


def test_pinned_config_and_replay_after_patch(
    database_client, project_path, headers, schema
):
    client = database_client
    start_headers = headers | {"Idempotency-Key": "a" * 128}
    run_path = f"{project_path}/runs"
    accepted = client.post(run_path, headers=start_headers)
    assert accepted.status_code == 202
    receipt = accepted.json()
    location = accepted.headers["Location"]
    assert receipt == {
        "run_id": receipt["run_id"],
        "status": "PENDING",
        "config_version": 1,
    }
    assert location == f"{RUNS_PATH}/{receipt['run_id']}"

    found = client.get(location, headers=headers)
    assert found.status_code == 200
    run = found.json()
    assert run["project_id"] == project_path.rsplit("/", 1)[-1]
    assert run["status"] == "PENDING"
    assert datetime.fromisoformat(run["scheduled_at"]).utcoffset() is not None
    assert run["started_at"] is None and run["finished_at"] is None
    assert "config_snapshot" not in run
    config = run["config"]
    assert config["keywords"] == [
        {"keyword_id": 0, "text": "Зёрна кофе"},
        {"keyword_id": 1, "text": "эспрессо"},
    ]
    assert config["company_id"] == 42
    assert config["platforms"] == ["fake_maps"]
    assert config["schedule"] == {"mode": "manual"}
    assert config["grid"] == {"size": 5, "radius_m": 100}
    assert [branch["location_id"] for branch in config["locations"]] == [102, 101]
    assert config["locations"][0] == {
        "location_id": 102,
        "external_place_id": "fake_place_102",
        "catalog_version": 1,
        "latitude": 55.7645,
        "longitude": 37.6056,
    }

    updated = client.patch(
        project_path,
        headers=headers,
        json={
            "config_version": 1,
            "keywords": ["чай"],
            "location_ids": [103],
            "grid": {"size": 7, "radius_m": 10_000},
        },
    )
    assert updated.status_code == 200
    replay = client.post(run_path, headers=start_headers)
    assert replay.status_code == 202
    assert replay.json() == receipt
    assert replay.headers["Location"] == location
    assert client.get(location, headers=headers).json() == run

    new_run = client.post(run_path, headers=headers | {"Idempotency-Key": "new"})
    assert new_run.status_code == 202
    assert new_run.json()["config_version"] == 2
    assert new_run.json()["run_id"] != receipt["run_id"]
    new_config = client.get(new_run.headers["Location"], headers=headers).json()[
        "config"
    ]
    assert new_config["keywords"] == [{"keyword_id": 0, "text": "чай"}]
    assert new_config["locations"][0]["external_place_id"] == "fake_place_103"
    assert new_config["grid"] == {"size": 7, "radius_m": 10_000}
    assert row_count(schema) == 2

    name, engine, _ = schema
    with pytest.raises(IntegrityError) as referenced, engine.begin() as connection:
        connection.execute(
            text(f"DELETE FROM {name}.project_config_versions WHERE version = 1")
        )
    assert referenced.value.orig.diag.constraint_name == "fk_run_config_version"


def test_start_uses_committed_version_after_concurrent_patch(
    database_client, project_path, headers, monkeypatch
):
    patch_locked = Event()
    post_attempted = asyncio.Event()
    get_project = projects.get_project
    get_version = projects.get_version

    async def wait_for_post(session, project, *, load_content=True):
        if load_content:
            patch_locked.set()
            await asyncio.wait_for(post_attempted.wait(), timeout=5)
        return await get_version(session, project, load_content=load_content)

    async def signal_post(*args, **kwargs):
        if patch_locked.is_set():
            post_attempted.set()
        return await get_project(*args, **kwargs)

    monkeypatch.setattr(projects, "get_version", wait_for_post)
    monkeypatch.setattr(projects, "get_project", signal_post)
    with ThreadPoolExecutor(max_workers=1) as pool:
        patch = pool.submit(
            database_client.patch,
            project_path,
            headers=headers,
            json={"config_version": 1, "keywords": ["чай"]},
        )
        assert patch_locked.wait(timeout=5)
        started = database_client.post(
            f"{project_path}/runs",
            headers=headers | {"Idempotency-Key": "race-with-patch"},
        )
        assert patch.result(timeout=5).status_code == 200

    assert started.status_code == 202
    assert started.json()["config_version"] == 2
    run = database_client.get(started.headers["Location"], headers=headers).json()
    assert run["config"]["keywords"] == [{"keyword_id": 0, "text": "чай"}]


def test_run_tenant_isolation(database_client, project_path, headers, auth, schema):
    client = database_client
    key = {"Idempotency-Key": "tenant-check"}
    start = client.post(f"{project_path}/runs", headers=headers | key)
    assert start.status_code == 202
    foreign = auth(PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE, tenant_id=2) | {
        "X-Tenant-ID": "1"
    }
    missing = client.post(f"{PROJECTS_PATH}/{uuid4()}/runs", headers=headers | key)
    denied = client.post(f"{project_path}/runs", headers=foreign | key)
    assert missing.status_code == denied.status_code == 404
    assert missing.json() == denied.json()
    missing = client.get(f"{RUNS_PATH}/{uuid4()}", headers=headers)
    denied = client.get(start.headers["Location"], headers=foreign)
    assert missing.status_code == denied.status_code == 404
    assert missing.json() == denied.json()
    assert row_count(schema) == 1


@pytest.mark.parametrize("radius", [99, 10_001])
def test_legacy_grid_must_be_updated_for_new_run(
    database_client, project_path, headers, schema, radius
):
    name, engine, _ = schema
    with engine.begin() as connection:
        connection.execute(
            text(f"UPDATE {name}.project_config_versions SET radius_m = :radius"),
            {"radius": radius},
        )
    assert (
        database_client.get(project_path, headers=headers).json()["grid"]["radius_m"]
        == radius
    )
    start_headers = headers | {"Idempotency-Key": "fix-and-retry"}
    rejected = database_client.post(f"{project_path}/runs", headers=start_headers)
    assert rejected.status_code == 409
    assert row_count(schema) == 0
    repaired = database_client.patch(
        project_path,
        headers=headers,
        json={"config_version": 1, "grid": {"size": 7, "radius_m": 10_000}},
    )
    assert repaired.status_code == 200
    accepted = database_client.post(f"{project_path}/runs", headers=start_headers)
    assert accepted.status_code == 202
    assert accepted.json()["config_version"] == 2


def test_concurrent_same_key_and_100_requests_one_run(
    database_client, project_path, headers, schema, monkeypatch
):
    barrier = asyncio.Barrier(2)
    get_project = projects.get_project

    async def concurrent_get(*args, **kwargs):
        assert kwargs["lock"] is True
        await asyncio.wait_for(barrier.wait(), timeout=5)
        return await get_project(*args, **kwargs)

    def post_run(_):
        return database_client.post(
            f"{project_path}/runs", headers=headers | {"Idempotency-Key": "same"}
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        with monkeypatch.context() as patch:
            patch.setattr(projects, "get_project", concurrent_get)
            responses = list(pool.map(post_run, range(2)))
        responses.extend(pool.map(post_run, range(98)))

    assert {result.status_code for result in responses} == {202}
    assert len({result.json()["run_id"] for result in responses}) == 1
    assert len({result.headers["Location"] for result in responses}) == 1
    assert row_count(schema) == 1

    new_run = database_client.post(
        f"{project_path}/runs", headers=headers | {"Idempotency-Key": "another"}
    )
    assert new_run.status_code == 202
    assert new_run.json()["run_id"] != responses[0].json()["run_id"]
    assert row_count(schema) == 2

    name, engine, _ = schema
    with pytest.raises(IntegrityError) as duplicate, engine.begin() as connection:
        connection.execute(
            text(
                f"UPDATE {name}.tracking_runs SET idempotency_key = 'same' WHERE id = :id"
            ),
            {"id": new_run.json()["run_id"]},
        )
    assert duplicate.value.orig.diag.constraint_name == "uq_run_project_key"


def test_rollback_after_insert_allows_retry(
    database_client, project_path, headers, schema
):
    def fail_after_insert(session, flush_context):
        raise RuntimeError("test failure after flush")

    session_class = database_client.app.state.sessions.class_.sync_session_class
    start_headers = headers | {"Idempotency-Key": "retry"}
    event.listen(session_class, "after_flush_postexec", fail_after_insert)
    try:
        with pytest.raises(RuntimeError, match="test failure after flush"):
            database_client.post(f"{project_path}/runs", headers=start_headers)
    finally:
        event.remove(session_class, "after_flush_postexec", fail_after_insert)

    assert row_count(schema) == 0
    accepted = database_client.post(f"{project_path}/runs", headers=start_headers)
    assert accepted.status_code == 202
    assert row_count(schema) == 1


def test_run_migration_downgrade_and_upgrade(
    database_client, project_path, headers, schema
):
    name, engine, config = schema
    start = database_client.post(
        f"{project_path}/runs",
        headers=headers | {"Idempotency-Key": "before-downgrade"},
    )
    assert start.status_code == 202
    command.downgrade(config, "0002")
    with engine.connect() as connection:
        assert (
            connection.execute(
                text("SELECT to_regclass(:table)"), {"table": f"{name}.tracking_runs"}
            ).scalar_one()
            is None
        )
        assert (
            connection.execute(
                text(f"SELECT count(*) FROM {name}.tracking_projects")
            ).scalar_one()
            == 1
        )
    command.upgrade(config, "0003")
    assert row_count(schema) == 0
    assert database_client.get(project_path, headers=headers).status_code == 200
    command.check(config)
