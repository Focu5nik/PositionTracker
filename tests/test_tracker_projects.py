from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker.src.tracker.projects import PROJECTS_PATH
from apps.tracker_contract import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE


def authorization(private_key_pem, *scopes, tenant_id=1):
    token = issue_tracker_token(
        tenant_id=tenant_id, scopes=list(scopes), private_key_pem=private_key_pem
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def headers(project_headers):
    return project_headers


@pytest.fixture
def payload(project_payload):
    return project_payload


@pytest.mark.parametrize(
    "extra",
    [
        {"catalog_code": "google"},
        {"company_id": False},
        {"platforms": ["fake_maps"]},
        {"location_ids": [101]},
        {"schedule": {"mode": "manual"}},
        {"keywords": [" x ", "x"]},
        {"keywords": ["\x00"]},
        {"keywords": []},
        {"grid": {"size": True, "radius_m": 100}},
        {"grid": {"size": 4, "radius_m": 100}},
        {"grid": {"size": 5, "radius_m": 150}},
        {"grid": {"size": 5, "radius_m": "100"}},
    ],
)
def test_project_validation(validation_client, headers, payload, extra):
    assert (
        validation_client.post(
            PROJECTS_PATH, json=payload | extra, headers=headers
        ).status_code
        == 422
    )


@pytest.mark.parametrize(
    "field", ["company_id", "catalog_code", "location_ids", "schedule"]
)
def test_patch_only_accepts_settings(validation_client, headers, field):
    response = validation_client.patch(
        f"{PROJECTS_PATH}/{uuid4()}",
        json={"config_version": 1, field: None},
        headers=headers,
    )
    assert response.status_code == 422


def test_project_scope(validation_client, private_key_pem, payload):
    for method, path, scopes in (
        ("POST", PROJECTS_PATH, [PROJECTS_READ_SCOPE]),
        ("PATCH", f"{PROJECTS_PATH}/{uuid4()}", [PROJECTS_READ_SCOPE]),
        ("GET", PROJECTS_PATH, [PROJECTS_WRITE_SCOPE]),
    ):
        assert validation_client.request(method, path, json=payload).status_code == 401
        signed = authorization(private_key_pem, *scopes)
        assert (
            validation_client.request(
                method, path, json=payload, headers=signed
            ).status_code
            == 403
        )


def post_project(client, headers, payload):
    response = client.post(PROJECTS_PATH, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.headers["Location"], response.json()


def test_project_round_trip_and_scoped_uniqueness(
    database_client, headers, payload, private_key_pem
):
    project_path, project = post_project(database_client, headers, payload)
    assert project["keywords"] == ["coffee", "pizza near me"]
    assert project["config_version"] == 1
    assert database_client.get(project_path, headers=headers).json() == project
    assert database_client.get(PROJECTS_PATH, headers=headers).json() == [project]
    assert (
        database_client.post(PROJECTS_PATH, json=payload, headers=headers).status_code
        == 409
    )

    other = authorization(
        private_key_pem, PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE, tenant_id=2
    )
    assert database_client.get(project_path, headers=other).status_code == 404
    assert database_client.get(PROJECTS_PATH, headers=other).json() == []
    assert (
        database_client.patch(
            project_path, json={"config_version": 1}, headers=other
        ).status_code
        == 404
    )
    post_project(database_client, other, payload)
    post_project(database_client, headers, payload | {"catalog_code": "fake_directory"})


def test_concurrent_patch_and_retry(database_client, headers, payload, schema):
    project_path, project = post_project(database_client, headers, payload)
    barrier = Barrier(2, timeout=10)

    def patch(keyword):
        barrier.wait()
        return database_client.patch(
            project_path,
            json={"config_version": 1, "keywords": [keyword]},
            headers=headers,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(patch, ("new", "another")))
    assert sorted(response.status_code for response in responses) == [200, 409]
    conflict = next(response for response in responses if response.status_code == 409)
    assert conflict.json()["current_version"] == 2
    response = database_client.patch(
        project_path,
        json={"config_version": 2, "grid": {"size": 7, "radius_m": 10000}},
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["config_version"] == 3
    _, engine, _ = schema
    with engine.connect() as conn:
        assert conn.execute(
            text(
                "SELECT radius_m FROM project_config_versions WHERE project_id=:id ORDER BY version_no"
            ),
            {"id": project["id"]},
        ).scalars().all() == [1000, 1000, 10_000]


def test_tracker_migration_rebuilds_empty_schema_and_refuses_legacy_rows(schema):
    _, engine, config = schema
    command.check(config)
    command.downgrade(config, "0003")
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tracking_projects (id, tenant_id, company_id, config_version) VALUES (:id, 1, 42, 1)"
            ),
            {"id": uuid4()},
        )
    with pytest.raises(DBAPIError, match="v0.7 upgrade requires an empty schema"):
        command.upgrade(config, "head")
    with engine.begin() as conn:
        assert (
            conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == "0003"
        )
        assert (
            conn.execute(text("SELECT count(*) FROM tracking_projects")).scalar_one()
            == 1
        )
        conn.execute(text("DELETE FROM tracking_projects"))
    command.upgrade(config, "head")
    command.check(config)
    command.downgrade(config, "base")
    command.upgrade(config, "head")


def test_tracker_downgrade_refuses_new_projects(
    database_client, schema, headers, payload
):
    post_project(database_client, headers, payload)
    _, engine, config = schema
    with pytest.raises(DBAPIError, match="v0.7 downgrade requires an empty schema"):
        command.downgrade(config, "0003")
    with engine.connect() as conn:
        assert (
            conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            == ScriptDirectory.from_config(config).get_current_head()
        )
        assert (
            conn.execute(text("SELECT count(*) FROM tracking_projects")).scalar_one()
            == 1
        )
