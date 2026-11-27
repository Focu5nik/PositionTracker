import httpx2

from apps.tracker_contract import (
    IDEMPOTENCY_HEADER,
    INTERNAL_API_PREFIX,
    INTERNAL_RUNS_PATH,
    MONOLITH_SERVICE,
    WHOAMI_SCOPE,
    Identity,
    RunBatchReceipt,
    RunCommand,
)


class TrackerResponseError(Exception):
    pass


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
