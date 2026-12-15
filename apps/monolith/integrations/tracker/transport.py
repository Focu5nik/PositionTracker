import httpx2

from apps.tracker_contract.runs import IDEMPOTENCY_HEADER

from .exceptions import TrackerError, TrackerTimeout


def request_tracker(
    base_url: str,
    path: str,
    *,
    token: str,
    method: str,
    retry_on_timeout: bool,
    body: bytes | None = None,
    params: dict[str, str] | None = None,
    idempotency_key: str | None = None,
) -> httpx2.Response:
    url = f"{base_url.rstrip('/')}{path}"
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if idempotency_key is not None:
        headers[IDEMPOTENCY_HEADER] = idempotency_key
    try:
        with httpx2.Client(
            timeout=2.0, follow_redirects=False, trust_env=False
        ) as client:
            try:
                response = client.request(
                    method, url, headers=headers, content=body, params=params
                )
            except httpx2.TimeoutException:
                if not retry_on_timeout:
                    raise
                response = client.request(
                    method, url, headers=headers, content=body, params=params
                )
    except httpx2.TimeoutException:
        raise TrackerTimeout from None
    except httpx2.HTTPError, httpx2.InvalidURL:
        raise TrackerError("Tracker request failed") from None
    return response
