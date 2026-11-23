import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import IntegrityError

from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker.src.tracker.core.db import database_url
from apps.tracker.src.tracker.main import create_app
from apps.tracker.src.tracker.projects import repository, service
from apps.tracker.src.tracker.projects.location_reader import CatalogLocation
from apps.tracker.src.tracker.projects.router import PROJECTS_PATH
from apps.tracker.src.tracker.projects.schemas import MAX_KEYWORDS, ProjectCreate
from apps.tracker_contract import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE


@pytest.fixture
def headers(private_key_pem):
    return authorization(private_key_pem, PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE)


def authorization(private_key_pem, *scopes, tenant_id=1):
    token = issue_tracker_token(
        tenant_id=tenant_id, scopes=list(scopes), private_key_pem=private_key_pem
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def payload():
    return {
        "company_id": 42,
        "location_ids": [102, 101],
        "keywords": ["  кофе\t  с собой ", "Кофе   с собой"],
        "platforms": ["fake_maps"],
        "grid": {"size": 5, "radius_m": 2000},
    }


@pytest.fixture
def client(public_key_pem, tracker_db_env):
    with TestClient(create_app(public_key_pem=public_key_pem, enable_dev_whoami=False)) as client:
        yield client


@pytest.mark.parametrize(
    ("method", "suffix", "scopes"),
    [
        ("GET", "", [PROJECTS_WRITE_SCOPE]),
        ("GET", "/{id}", [PROJECTS_WRITE_SCOPE]),
        ("POST", "", [PROJECTS_READ_SCOPE]),
        ("PATCH", "/{id}", [PROJECTS_READ_SCOPE]),
    ],
)
def test_scope_is_required(client, private_key_pem, payload, method, suffix, scopes):
    path = PROJECTS_PATH + suffix.format(id=uuid4())
    bodies = {"POST": payload, "PATCH": {"config_version": 1}}
    body = {"json": bodies[method]} if method in bodies else {}
    assert client.request(method, path, **body).status_code == 401
    denied = client.request(method, path, headers=authorization(private_key_pem, *scopes), **body)
    assert denied.status_code == 403


@pytest.mark.parametrize(
    "invalid_fields",
    [
        {"keywords": []},
        {"keywords": [" \t "]},
        {"keywords": [" кофе  с собой", "кофе\tс собой "]},
        {"keywords": [f"keyword {index}" for index in range(MAX_KEYWORDS + 1)]},
        {"keywords": ["x" * 201]},
        {"keywords": ["кофе\x00"]},
        {"location_ids": []},
        {"location_ids": [101, 101]},
        {"location_ids": ["101"]},
        {"company_id": 2**63},
        {"grid": {"size": 4, "radius_m": 100}},
        {"grid": {"size": "5", "radius_m": 100}},
        {"grid": {"size": 3, "radius_m": 0}},
        {"grid": {"size": 7, "radius_m": True}},
        {"grid": {"size": 7, "radius_m": 99.999}},
        {"grid": {"size": 7, "radius_m": 10_000.001}},
        {"platforms": ["legacy_maps"]},
        {"platforms": ["fake_maps", "fake_maps"]},
        {"schedule": {"mode": "daily"}},
        {"tenant_id": 7},
    ],
)
def test_invalid_project_input(client, headers, payload, invalid_fields):
    response = client.post(
        PROJECTS_PATH, json=payload | invalid_fields, headers=headers
    )
    assert response.status_code == 422


def test_nonfinite_radius_is_unprocessable(client, headers, payload):
    response = client.post(
        PROJECTS_PATH,
        content=json.dumps(payload).replace("2000", "1e309"),
        headers=headers | {"Content-Type": "application/json"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize(
    "patch",
    [
        {"keywords": ["coffee"]},
        {"config_version": 0},
        {"config_version": 1, "grid": None},
        {"config_version": 1, "company_id": 42},
        {"config_version": 1, "grid": {"size": 5, "radius_m": 99.999}},
        {"config_version": 1, "grid": {"size": 5, "radius_m": 10_000.001}},
    ],
)
def test_invalid_patch_input(client, headers, patch):
    response = client.patch(f"{PROJECTS_PATH}/{uuid4()}", json=patch, headers=headers)
    assert response.status_code == 422


def test_catalog_fixture_checks_company_and_tenant(client, private_key_pem, headers, payload):
    for invalid in [{"company_id": 43}, {"location_ids": [102, 999]}]:
        response = client.post(PROJECTS_PATH, json=payload | invalid, headers=headers)
        assert response.status_code == 422
        assert response.json() == {"detail": "Unknown company or project location"}

    response = client.post(
        PROJECTS_PATH,
        json=payload,
        headers=authorization(private_key_pem, PROJECTS_WRITE_SCOPE, tenant_id=2)
        | {"X-Tenant-ID": "1"},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("size", [3, 5, 7])
@pytest.mark.parametrize("radius_m", [100, 10_000])
def test_grid_and_keyword_limits_accept_boundaries(payload, size, radius_m):
    data = ProjectCreate.model_validate(
        payload
        | {
            "grid": {"size": size, "radius_m": radius_m},
            "keywords": ["x" * 200]
            + [str(number) for number in range(MAX_KEYWORDS - 1)],
        }
    )
    assert data.grid.radius_m == radius_m
    assert len(data.keywords) == MAX_KEYWORDS


@pytest.mark.parametrize(
    ("latitude", "longitude", "valid"),
    [
        (-90, 180, True),
        (90, -180, True),
        (-90.1, 0, False),
        (0, 180.1, False),
        (float("nan"), 0, False),
    ],
)
def test_fixture_coordinate_bounds(latitude, longitude, valid):
    location = {
        "location_id": 101,
        "version": 1,
        "external_place_id": "fake_101",
        "latitude": latitude,
        "longitude": longitude,
    }
    if valid:
        assert CatalogLocation.model_validate(location).longitude == longitude
    else:
        with pytest.raises(ValidationError):
            CatalogLocation.model_validate(location)


@pytest.fixture
def schema(monkeypatch):
    if os.getenv("RUN_TRACKER_DB_TESTS") != "1":
        pytest.skip("requires PostgreSQL with permission to create a test schema")

    name = f"test_projects_{uuid4().hex}"
    engine = create_engine(database_url(), hide_parameters=True)
    with engine.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA {name}")
    monkeypatch.setenv("PGOPTIONS", f"-c search_path={name}")
    config = Config(toml_file="pyproject.toml")
    try:
        command.upgrade(config, "head")
        yield name, engine, config
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {name} CASCADE")
        engine.dispose()


@pytest.fixture
def database_client(schema, public_key_pem):
    with TestClient(
        create_app(public_key_pem=public_key_pem, enable_dev_whoami=False),
        backend_options={"loop_factory": asyncio.SelectorEventLoop},
    ) as client:
        yield client


def post_project(client, headers, payload):
    response = client.post(PROJECTS_PATH, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.headers["Location"], response.json()


def test_tracker_project_round_trip_and_tenant_isolation(
    database_client, private_key_pem, headers, payload
):
    path, project = post_project(database_client, headers, payload)
    assert path == f"{PROJECTS_PATH}/{project['id']}"
    assert project == payload | {
        "id": project["id"],
        "tenant_id": 1,
        "config_version": 1,
        "schedule": {"mode": "manual"},
        "keywords": ["кофе с собой", "Кофе с собой"],
    }
    spoofed_own = headers | {"X-Tenant-ID": "2"}
    engine = database_client.app.state.sessions.kw["bind"].sync_engine
    selects = []

    def record_select(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT"):
            selects.append(statement)

    event.listen(engine, "before_cursor_execute", record_select)
    try:
        assert database_client.get(path, headers=spoofed_own).json() == project
    finally:
        event.remove(engine, "before_cursor_execute", record_select)
    assert len(selects) == 3
    assert "JOIN project_config_versions" in selects[0]
    assert database_client.get(PROJECTS_PATH, headers=headers).json() == [project]
    second_path, second_project = post_project(
        database_client, headers, payload | {"keywords": ["чай"]}
    )
    assert second_project["config_version"] == project["config_version"] == 1
    assert database_client.get(second_path, headers=headers).json() == second_project
    assert database_client.get(path, headers=headers).json() == project
    foreign = authorization(
        private_key_pem, PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE, tenant_id=2
    ) | {"X-Tenant-ID": "1"}
    own_missing = database_client.get(f"{PROJECTS_PATH}/{uuid4()}", headers=headers)
    foreign_detail = database_client.get(path, headers=foreign)
    assert own_missing.status_code == foreign_detail.status_code == 404
    assert own_missing.json() == foreign_detail.json()
    assert (
        database_client.patch(
            path, headers=foreign, json={"config_version": 1}
        ).status_code
        == 404
    )
    assert database_client.get(PROJECTS_PATH, headers=foreign).json() == []
    assert (
        database_client.get("/internal/v1/whoami", headers=headers).status_code == 404
    )


def test_patch_preserves_snapshots_and_invalid_requests_leave_no_rows(
    database_client, schema, headers, payload
):
    name, engine, _ = schema
    assert (
        database_client.post(
            PROJECTS_PATH, json=payload | {"location_ids": [999]}, headers=headers
        ).status_code
        == 422
    )
    path, project = post_project(database_client, headers, payload)
    assert (
        database_client.patch(
            path,
            headers=headers,
            json={"config_version": 1, "location_ids": [103, 999]},
        ).status_code
        == 422
    )
    assert database_client.get(path, headers=headers).json() == project

    patch = {
        "config_version": 1,
        "location_ids": [103],
        "keywords": [" чай  "],
        "grid": {"size": 7, "radius_m": 1500},
    }
    updated = database_client.patch(path, json=patch, headers=headers)
    assert updated.status_code == 200
    assert updated.json() == project | patch | {
        "config_version": 2,
        "keywords": ["чай"],
    }
    assert database_client.get(PROJECTS_PATH, headers=headers).json() == [
        updated.json()
    ]
    no_change = database_client.patch(
        path, json={"config_version": 2, "keywords": [" чай "]}, headers=headers
    )
    assert no_change.status_code == 200
    assert no_change.json() == updated.json()

    with engine.connect() as connection:
        assert (
            connection.execute(
                text(f"SELECT count(*) FROM {name}.tracking_projects")
            ).scalar_one()
            == 1
        )
        assert connection.execute(
            text(
                f"SELECT version, grid_size, radius_m FROM {name}.project_config_versions ORDER BY version"
            )
        ).all() == [(1, 5, 2000), (2, 7, 1500)]
        assert connection.execute(
            text(
                f"SELECT version, text FROM {name}.project_keywords ORDER BY version, position"
            )
        ).all() == [(1, "кофе с собой"), (1, "Кофе с собой"), (2, "чай")]
        assert connection.execute(
            text(
                f"SELECT version, location_id, latitude, longitude, external_place_id, catalog_version "
                f"FROM {name}.project_locations ORDER BY version, position"
            )
        ).all() == [
            (1, 102, 55.7645, 37.6056, "fake_place_102", 1),
            (1, 101, 55.7558, 37.6176, "fake_place_101", 1),
            (2, 103, 55.7317, 37.6055, "fake_place_103", 1),
        ]


@pytest.mark.parametrize(("old_radius", "new_radius"), [(99, 100), (10_001, 10_000)])
def test_legacy_radius_remains_readable_and_can_be_replaced(
    database_client, schema, headers, payload, old_radius, new_radius
):
    name, engine, _ = schema
    path, project = post_project(database_client, headers, payload)
    with engine.begin() as connection:
        connection.execute(
            text(
                f"UPDATE {name}.project_config_versions "
                "SET radius_m = :radius WHERE project_id = :project_id"
            ),
            {"project_id": project["id"], "radius": old_radius},
        )
    legacy = project | {"grid": {"size": 5, "radius_m": old_radius}}
    assert database_client.get(path, headers=headers).json() == legacy
    assert database_client.get(PROJECTS_PATH, headers=headers).json() == [legacy]

    updated = database_client.patch(
        path, headers=headers, json={"config_version": 1, "keywords": ["чай"]}
    )
    assert updated.status_code == 200
    assert updated.json() == legacy | {"keywords": ["чай"], "config_version": 2}

    grid = {"size": 5, "radius_m": new_radius}
    repaired = database_client.patch(
        path, headers=headers, json={"config_version": 2, "grid": grid}
    )
    assert repaired.status_code == 200
    assert repaired.json() == updated.json() | {"grid": grid, "config_version": 3}
    repeat = database_client.patch(
        path, headers=headers, json={"config_version": 3, "grid": grid}
    )
    assert repeat.status_code == 200
    assert repeat.json() == repaired.json()

    with engine.connect() as connection:
        assert connection.execute(
            text(
                f"SELECT version, radius_m FROM {name}.project_config_versions "
                "ORDER BY version"
            )
        ).all() == [(1, old_radius), (2, old_radius), (3, new_radius)]


def test_concurrent_patch_conflicts_then_can_retry(
    database_client, monkeypatch, headers, payload
):
    path, _ = post_project(database_client, headers, payload)
    original = repository.get_project
    attempts = asyncio.Barrier(2)

    async def concurrent_get(*args, **kwargs):
        if kwargs.get("lock"):
            await asyncio.wait_for(attempts.wait(), timeout=5)
        return await original(*args, **kwargs)

    with monkeypatch.context() as local_patch:
        local_patch.setattr(repository, "get_project", concurrent_get)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(
                pool.map(
                    lambda keyword: database_client.patch(
                        path,
                        json={"config_version": 1, "keywords": [keyword]},
                        headers=headers,
                    ),
                    ["чай", "какао"],
                )
            )

    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response for response in responses if response.status_code == 200)
    conflict = next(response for response in responses if response.status_code == 409)
    assert winner.json()["config_version"] == conflict.json()["current_version"] == 2
    assert database_client.get(path, headers=headers).json() == winner.json()
    retry = database_client.patch(
        path,
        headers=headers,
        json={
            "config_version": conflict.json()["current_version"],
            "keywords": ["пекарня"],
        },
    )
    assert retry.status_code == 200
    assert retry.json()["config_version"] == 3
    assert retry.json()["keywords"] == ["пекарня"]


def test_failed_snapshot_insert_rolls_back_version(
    database_client, monkeypatch, headers, payload
):
    path, project = post_project(database_client, headers, payload)
    make_snapshot = service.make_snapshot

    def invalid_snapshot(*args):
        snapshot = make_snapshot(*args)
        snapshot.keywords[1].position = snapshot.keywords[0].position
        return snapshot

    patch = {"config_version": 1, "keywords": ["чай", "какао"]}
    with monkeypatch.context() as local_patch:
        local_patch.setattr(service, "make_snapshot", invalid_snapshot)
        with pytest.raises(IntegrityError):
            database_client.patch(path, json=patch, headers=headers)

    assert database_client.get(path, headers=headers).json() == project
    retry = database_client.patch(path, json=patch, headers=headers)
    assert retry.status_code == 200
    assert retry.json()["config_version"] == 2


def test_alembic_downgrade_and_reupgrade(schema):
    name, engine, config = schema
    command.check(config)
    command.downgrade(config, "0001")
    with engine.connect() as connection:
        assert (
            connection.execute(
                text(f"SELECT version_num FROM {name}.alembic_version")
            ).scalar_one()
            == "0001"
        )
        tables = (
            connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = :name"
                ),
                {"name": name},
            )
            .scalars()
            .all()
        )
        assert tables == ["alembic_version"]
    command.upgrade(config, "head")
    command.check(config)
