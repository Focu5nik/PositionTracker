import httpx2

from apps.tracker_contract.runs import IDEMPOTENCY_HEADER


class TrackerError(Exception):
    pass


class TrackerTimeout(TrackerError):
    pass


class TrackerStatusError(TrackerError):
    def __init__(self, response: httpx2.Response) -> None:
        super().__init__("Unexpected Tracker HTTP status")
        self.response = response


def request_tracker(
    base_url: str,
    path: str,
    *,
    token: str,
    method: str,
    expected_status: int | None,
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
        response.raise_for_status()
    except httpx2.TimeoutException:
        raise TrackerTimeout from None
    except httpx2.HTTPStatusError as exc:
        raise TrackerStatusError(exc.response) from None
    except httpx2.HTTPError, httpx2.InvalidURL:
        raise TrackerError("Tracker request failed") from None
    if expected_status is not None and response.status_code != expected_status:
        raise TrackerError("Unexpected Tracker response status")
    return response
