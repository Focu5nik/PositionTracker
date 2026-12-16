import asyncio
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from apps.tracker.src.tracker.core.db import database_url

SUITES = {"fast", "integration", "django_postgres", "migration", "delivery", "smoke"}


def pytest_addoption(parser):
    parser.addoption("--no-skips", action="store_true", help="Fail on skipped tests")


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    for item in items:
        suites = SUITES.intersection(mark.name for mark in item.iter_markers())
        if len(suites) != 1:
            raise pytest.UsageError(
                f"{item.nodeid} needs exactly one suite, got {sorted(suites)}"
            )
        if ("smoke" in suites) != item.path.is_relative_to(
            Path(__file__).parent / "smoke"
        ):
            raise pytest.UsageError(
                f"{item.nodeid} must match the tests/smoke directory"
            )
        if item.get_closest_marker("tracker_only") and item.get_closest_marker(
            "monolith_only"
        ):
            raise pytest.UsageError(f"{item.nodeid} cannot exclude both containers")
        if "schema" in item.fixturenames and suites.isdisjoint(
            {"integration", "delivery", "migration"}
        ):
            raise pytest.UsageError(f"{item.nodeid} requires Tracker PostgreSQL")


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    if report.skipped and item.config.getoption("--no-skips"):
        report.outcome = "failed"
        report.longrepr = f"Unexpected skip in {item.nodeid}: {report.longrepr}"
    return report


@pytest.fixture(scope="session")
def rsa_key():
    return generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def private_key_pem(rsa_key):
    return rsa_key.private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
    ).decode()


@pytest.fixture(scope="session")
def public_key_pem(rsa_key):
    return (
        rsa_key.public_key()
        .public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )


@pytest.fixture
def tracker_db_env(monkeypatch):
    monkeypatch.setenv("TRACKER_DB_HOST", "localhost")
    monkeypatch.setenv("TRACKER_DB_NAME", "tracker_test")
    monkeypatch.setenv("TRACKER_DB_USER", "tracker_test")
    monkeypatch.setenv("TRACKER_DB_PASSWORD", "")


@contextmanager
def migrated_schema():
    if os.getenv("RUN_TRACKER_DB_TESTS") != "1":
        pytest.skip("requires PostgreSQL with permission to create a test schema")

    name = f"test_tracker_{uuid4().hex}"
    admin_engine = create_engine(database_url(), hide_parameters=True)
    with admin_engine.begin() as connection:
        connection.exec_driver_sql(f"CREATE SCHEMA {name}")
    options = f"-c search_path={name}"
    engine = create_engine(
        database_url(), hide_parameters=True, connect_args={"options": options}
    )
    config = Config(toml_file="pyproject.toml")
    try:
        with pytest.MonkeyPatch.context() as env:
            env.setenv("PGOPTIONS", options)
            command.upgrade(config, "head")
        yield name, engine, config
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f"DROP SCHEMA {name} CASCADE")
        admin_engine.dispose()


@pytest.fixture(scope="session")
def reusable_schema():
    with migrated_schema() as schema:
        name, engine, _ = schema
        tables = inspect(engine).get_table_names(schema=name)
        quote = engine.dialect.identifier_preparer.quote
        targets = ", ".join(
            f"{name}.{quote(table)}" for table in tables if table != "alembic_version"
        )
        yield schema, targets


@pytest.fixture
def schema(request, monkeypatch):
    integration = request.node.get_closest_marker("integration")
    if integration and integration.kwargs.get("reuse_schema"):
        if request.node.get_closest_marker("race") or request.node.get_closest_marker(
            "e2e"
        ):
            pytest.fail("Concurrent and cross-process tests require an isolated schema")
        shared, targets = request.getfixturevalue("reusable_schema")
        name, engine, _ = shared
        monkeypatch.setenv("PGOPTIONS", f"-c search_path={name}")
        with engine.begin() as connection:
            connection.exec_driver_sql("SET LOCAL lock_timeout = '5s'")
            connection.exec_driver_sql(f"TRUNCATE TABLE {targets} RESTART IDENTITY")
        yield shared
    else:
        with migrated_schema() as isolated:
            monkeypatch.setenv("PGOPTIONS", f"-c search_path={isolated[0]}")
            yield isolated


@pytest.fixture
def database_client(schema, public_key_pem):
    from apps.tracker.src.tracker.main import create_app

    with TestClient(
        create_app(public_key_pem=public_key_pem, enable_dev_whoami=False),
        backend_options={"loop_factory": asyncio.SelectorEventLoop},
    ) as client:
        yield client


@pytest.fixture
def tracker_over_http(schema, public_key_pem):
    from apps.tracker.src.tracker.main import create_app

    app = create_app(public_key_pem=public_key_pem, enable_dev_whoami=False)
    server = uvicorn.Server(
        uvicorn.Config(app, loop="none", access_log=False, log_level="warning")
    )
    with (
        socket.create_server(("127.0.0.1", 0)) as listener,
        ThreadPoolExecutor(max_workers=1) as executor,
    ):
        started = executor.submit(
            asyncio.run,
            server.serve(sockets=[listener]),
            loop_factory=asyncio.SelectorEventLoop,
        )
        try:
            deadline = time.monotonic() + 8
            while (
                not server.started
                and not started.done()
                and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            assert server.started
            yield f"http://127.0.0.1:{listener.getsockname()[1]}"
        finally:
            server.should_exit = True
            started.result(timeout=8)


@pytest.fixture
def project_headers(private_key_pem):
    from tests.helpers.tracker import authorization

    return authorization(
        private_key_pem, "tracker:projects:read", "tracker:projects:write"
    )


@pytest.fixture
def project_payload():
    return {
        "catalog_code": "fake_maps",
        "keywords": [" pizza  near me ", "coffee"],
        "grid": {"size": 5, "radius_m": 1000},
    }


@pytest.fixture
def validation_client(public_key_pem, tracker_db_env):
    from apps.tracker.src.tracker.core.db import get_db
    from apps.tracker.src.tracker.main import create_app

    app = create_app(public_key_pem=public_key_pem)

    async def unused_session():
        yield None

    app.dependency_overrides[get_db] = unused_session
    with TestClient(app) as client:
        yield client
