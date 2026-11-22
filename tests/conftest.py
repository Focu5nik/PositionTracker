import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)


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
