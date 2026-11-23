import asyncio
import os
from uuid import uuid4

import pytest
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
from sqlalchemy import create_engine

from apps.tracker.src.tracker.core.db import database_url


@pytest.fixture(scope="session")
def rsa_key():
    return generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def private_key_pem(rsa_key):
    return rsa_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()


@pytest.fixture(scope="session")
def public_key_pem(rsa_key):
    return rsa_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode()


@pytest.fixture
def tracker_db_env(monkeypatch):
    monkeypatch.setenv("TRACKER_DB_HOST", "localhost")
    monkeypatch.setenv("TRACKER_DB_NAME", "tracker_test")
    monkeypatch.setenv("TRACKER_DB_USER", "tracker_test")
    monkeypatch.setenv("TRACKER_DB_PASSWORD", "")


@pytest.fixture
def schema(monkeypatch):
    if os.getenv("RUN_TRACKER_DB_TESTS") != "1":
        pytest.skip("requires PostgreSQL with permission to create a test schema")

    name = f"test_tracker_{uuid4().hex}"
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
    from apps.tracker.src.tracker.main import create_app

    with TestClient(
        create_app(public_key_pem=public_key_pem, enable_dev_whoami=False),
        backend_options={"loop_factory": asyncio.SelectorEventLoop},
    ) as client:
        yield client
