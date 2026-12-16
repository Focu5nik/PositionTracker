import pytest
from fastapi.testclient import TestClient

from apps.monolith.integrations.tracker.tokens import issue_tracker_token
from apps.tracker.src.tracker.core.db import get_db
from apps.tracker.src.tracker.main import create_app
from apps.tracker_contract.auth import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE

pytestmark = pytest.mark.fast

PREVIEW_PATH = "/api/v1/grids/preview"


@pytest.fixture
def client(public_key_pem, tracker_db_env):
    def unexpected_db():
        pytest.fail("Grid preview accessed the database")

    app = create_app(public_key_pem=public_key_pem, enable_dev_whoami=False)
    app.dependency_overrides[get_db] = unexpected_db
    with TestClient(app) as client:
        yield client


def authorization(private_key_pem, scope):
    token = issue_tracker_token(
        tenant_id=1, scopes=[scope], private_key_pem=private_key_pem
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def headers(private_key_pem):
    return authorization(private_key_pem, PROJECTS_READ_SCOPE)


@pytest.fixture
def data():
    return {"center_lat": 55.7558, "center_lon": 37.6176, "size": 5, "radius_m": 2000}


def test_grid_preview_returns_deterministic_json(client, headers, data):
    response = client.post(PREVIEW_PATH, json=data, headers=headers)
    repeat = client.post(PREVIEW_PATH, json=data, headers=headers)

    assert response.status_code == repeat.status_code == 200
    assert response.content == repeat.content
    points = response.json()["points"]
    assert len(points) == 25
    assert len({(point["latitude"], point["longitude"]) for point in points}) == 25
    assert [point["key"] for point in points] == [
        f"{row}:{col}" for row in range(5) for col in range(5)
    ]
    assert points[12] == {
        "row": 2,
        "col": 2,
        "latitude": 55.7558,
        "longitude": 37.6176,
        "key": "2:2",
    }


def test_grid_preview_requires_project_read_scope(client, private_key_pem, data):
    assert client.post(PREVIEW_PATH, json=data).status_code == 401
    write_headers = authorization(private_key_pem, PROJECTS_WRITE_SCOPE)
    assert (
        client.post(PREVIEW_PATH, json=data, headers=write_headers).status_code == 403
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("center_lat", 91),
        ("center_lon", -181),
        ("size", 4),
        ("size", "5"),
        ("radius_m", True),
        ("radius_m", 99.999),
        ("radius_m", 10_000.001),
        ("radius_m", 150),
        ("radius_m", 300),
        ("radius_m", 750),
        ("radius_m", 1500),
        ("radius_m", 6000),
        ("project_id", 42),
    ],
)
def test_grid_preview_rejects_invalid_fields(client, headers, data, field, value):
    response = client.post(PREVIEW_PATH, json=data | {field: value}, headers=headers)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field]


def test_grid_preview_rejects_nonfinite_number(client, headers):
    response = client.post(
        PREVIEW_PATH,
        content='{"center_lat":0,"center_lon":0,"size":3,"radius_m":1e309}',
        headers=headers | {"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "radius_m"]


@pytest.mark.parametrize("radius_m", [100, 10_000])
def test_grid_preview_accepts_pole_and_radius_boundaries(client, headers, radius_m):
    response = client.post(
        PREVIEW_PATH,
        json={"center_lat": 90, "center_lon": 180, "size": 3, "radius_m": radius_m},
        headers=headers,
    )
    assert response.status_code == 200
    points = response.json()["points"]
    assert len(points) == 9
    assert (points[4]["latitude"], points[4]["longitude"]) == (90, 180)
