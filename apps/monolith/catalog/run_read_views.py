from uuid import UUID

import httpx2
from django.conf import settings
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.monolith.tracker_client import TrackerResponseError, fetch_tracking_read
from apps.tracker_contract import PROJECTS_PATH, PROJECTS_READ_SCOPE
from apps.tracker_read_contract import (
    RUNS_PATH,
    CompanyRunHistoryPage,
    RunGridReport,
    RunHistoryPage,
    RunRead,
    RunSummary,
)

from .tracker_access import get_tracking_company, issue_company_token

type RunResource = (
    CompanyRunHistoryPage | RunHistoryPage | RunRead | RunSummary | RunGridReport
)


def history_query(request: HttpRequest) -> dict[str, str]:
    return {
        name: request.GET[name] for name in ("limit", "cursor") if name in request.GET
    }


def company_run_history(request: HttpRequest, company_id: int) -> JsonResponse:
    return read_run_resource(
        request,
        company_id,
        RUNS_PATH,
        CompanyRunHistoryPage,
        params=history_query(request),
    )


@transaction.non_atomic_requests
@never_cache
@require_GET
def project_run_history(
    request: HttpRequest, company_id: int, project_id: UUID
) -> JsonResponse:
    return read_run_resource(
        request,
        company_id,
        f"{PROJECTS_PATH}/{project_id}/runs",
        RunHistoryPage,
        params=history_query(request),
        expected_id=project_id,
    )


@transaction.non_atomic_requests
@never_cache
@require_GET
def run_status(request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
    return read_run_resource(
        request, company_id, f"{RUNS_PATH}/{run_id}", RunRead, expected_id=run_id
    )


@transaction.non_atomic_requests
@never_cache
@require_GET
def run_summary(request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
    return read_run_resource(
        request,
        company_id,
        f"{RUNS_PATH}/{run_id}/summary",
        RunSummary,
        expected_id=run_id,
    )


@transaction.non_atomic_requests
@never_cache
@require_GET
def run_grid(request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
    return read_run_resource(
        request,
        company_id,
        f"{RUNS_PATH}/{run_id}/grid",
        RunGridReport,
        expected_id=run_id,
    )


def read_run_resource(
    request: HttpRequest,
    company_id: int,
    path: str,
    schema: type[RunResource],
    *,
    params: dict[str, str] | None = None,
    expected_id: UUID | None = None,
) -> JsonResponse:
    company = get_tracking_company(request, company_id, write=False)
    if isinstance(company, JsonResponse):
        return company
    try:
        token = issue_company_token(company, PROJECTS_READ_SCOPE)
    except ValueError:
        return JsonResponse({"detail": "Tracker integration unavailable."}, status=503)

    try:
        result = fetch_tracking_read(
            settings.TRACKER_BASE_URL, path, token=token, schema=schema, params=params
        )
    except httpx2.TimeoutException:
        return JsonResponse({"detail": "Tracker request timed out."}, status=504)
    except httpx2.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return JsonResponse({"detail": "Resource not found."}, status=404)
        if exc.response.status_code == 422 and params is not None:
            return JsonResponse({"detail": "Invalid history pagination."}, status=422)
        return JsonResponse({"detail": "Tracker request failed."}, status=502)
    except httpx2.HTTPError, httpx2.InvalidURL, TrackerResponseError:
        return JsonResponse({"detail": "Tracker request failed."}, status=502)

    response_company = (
        result.config.company_id if isinstance(result, RunRead) else result.company_id
    )
    if response_company != company.id:
        return JsonResponse({"detail": "Resource not found."}, status=404)
    if not isinstance(result, CompanyRunHistoryPage):
        resource_id = (
            result.project_id if isinstance(result, RunHistoryPage) else result.run_id
        )
        if resource_id != expected_id:
            return JsonResponse({"detail": "Tracker request failed."}, status=502)
    return JsonResponse(result.model_dump(mode="json"))
