from uuid import UUID

import httpx2
from pydantic import BaseModel, TypeAdapter

from apps.tracker_contract import (
    IDEMPOTENCY_HEADER,
    INTERNAL_API_PREFIX,
    INTERNAL_RUNS_PATH,
    MONOLITH_SERVICE,
    PROJECTS_PATH,
    WHOAMI_SCOPE,
    Identity,
    ProjectRead,
    RunBatchReceipt,
    RunCommand,
)

PROJECT_LIST = TypeAdapter(list[ProjectRead])


class TrackerResponseError(Exception):
    pass


def request_tracker(
    base_url: str,
    path: str,
    *,
    token: str,
    method: str,
    body: bytes | None = None,
    params: dict[str, str] | None = None,
) -> httpx2.Response:
    url = f"{base_url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    with httpx2.Client(timeout=2.0, follow_redirects=False, trust_env=False) as client:
        try:
            response = client.request(
                method, url, headers=headers, content=body, params=params
            )
        except httpx2.TimeoutException:
            if method != "GET":
                raise
            response = client.get(url, headers=headers, params=params)
    response.raise_for_status()
    if response.status_code != (201 if method == "POST" else 200):
        raise TrackerResponseError("Unexpected Tracker response status")
    return response


def fetch_tracking_read[Result: BaseModel](
    base_url: str,
    path: str,
    *,
    token: str,
    schema: type[Result],
    params: dict[str, str] | None = None,
) -> Result:
    response = request_tracker(base_url, path, token=token, method="GET", params=params)
    try:
        return schema.model_validate_json(response.content, strict=True)
    except ValueError:
        raise TrackerResponseError("Invalid Tracker response") from None


def request_tracking_projects(
    base_url: str,
    *,
    token: str,
    method: str,
    project_id: UUID | None,
    body: bytes | None,
) -> ProjectRead | list[ProjectRead]:
    path = PROJECTS_PATH if project_id is None else f"{PROJECTS_PATH}/{project_id}"
    response = request_tracker(base_url, path, token=token, method=method, body=body)
    try:
        if method == "GET" and project_id is None:
            return PROJECT_LIST.validate_json(response.content, strict=True)
        project = ProjectRead.model_validate_json(response.content, strict=True)
    except ValueError:
        raise TrackerResponseError("Invalid Tracker response") from None
    if project_id is not None and project.id != project_id:
        raise TrackerResponseError("Unexpected Tracker project ID")
    return project


def submit_tracking_runs(
    base_url: str, *, token: str, key: str, command: RunCommand
) -> RunBatchReceipt:
    payload = command.model_dump(mode="json")
    headers = {"Authorization": f"Bearer {token}", IDEMPOTENCY_HEADER: key}
    url = f"{base_url.rstrip('/')}{INTERNAL_RUNS_PATH}"
    with httpx2.Client(timeout=2.0, follow_redirects=False, trust_env=False) as client:
        try:
            response = client.post(url, headers=headers, json=payload)
        except httpx2.TimeoutException:
            response = client.post(url, headers=headers, json=payload)
    response.raise_for_status()
    if response.status_code != 202:
        raise TrackerResponseError("Unexpected Tracker response status")
    try:
        receipt = RunBatchReceipt.model_validate_json(response.content, strict=True)
    except ValueError:
        raise TrackerResponseError("Invalid Tracker response") from None
    if [run.catalog_code for run in receipt.runs] != sorted(command.catalogs):
        raise TrackerResponseError("Unexpected Tracker catalogs")
    return receipt


def fetch_tracker_identity(base_url: str, *, token: str, tenant_id: int) -> Identity:
    response = httpx2.get(
        f"{base_url.rstrip('/')}{INTERNAL_API_PREFIX}/whoami",
        headers={"Authorization": f"Bearer {token}"},
        timeout=2.0,
        follow_redirects=False,
        trust_env=False,
    )
    response.raise_for_status()
    try:
        identity = Identity.model_validate(response.json(), strict=True)
    except ValueError:
        raise TrackerResponseError("Invalid Tracker response") from None

    if (identity.service, identity.tenant_id, identity.scopes) != (
        MONOLITH_SERVICE,
        tenant_id,
        [WHOAMI_SCOPE],
    ):
        raise TrackerResponseError("Unexpected Tracker identity")
    return identity
