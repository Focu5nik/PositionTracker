from apps.monolith.integrations.tracker.tokens import issue_tracker_token
from apps.tracker.src.tracker.projects import PROJECTS_PATH
from apps.tracker_contract.catalog import CatalogCode
from apps.tracker_contract.runs import INTERNAL_RUNS_PATH, RUNS_PATH

CATALOGS = [code.value for code in CatalogCode]


def authorization(private_key_pem, *scopes, tenant_id=1, company_id=42):
    token = issue_tracker_token(
        tenant_id=tenant_id,
        company_id=company_id,
        scopes=list(scopes),
        private_key_pem=private_key_pem,
    )
    return {"Authorization": f"Bearer {token}"}


def post_project(client, headers, payload):
    response = client.post(PROJECTS_PATH, json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.headers["Location"], response.json()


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


def cells(grid):
    return [cell for group in grid["keyword_results"] for cell in group["cells"]]
