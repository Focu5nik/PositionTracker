from uuid import UUID

import httpx2
from django.conf import settings
from django.db import transaction
from django.http import HttpRequest, JsonResponse
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from pydantic import TypeAdapter

from apps.monolith.tracker_client import TrackerResponseError, request_tracking_projects
from apps.tracker_contract import PROJECTS_READ_SCOPE, PROJECTS_WRITE_SCOPE, CatalogId

from .tracker_access import get_tracking_company, issue_company_token

CONFIG_VERSION = TypeAdapter(CatalogId)


@transaction.non_atomic_requests
@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def tracking_projects(request: HttpRequest, company_id: int) -> JsonResponse:
    return project_response(request, company_id, None)


@transaction.non_atomic_requests
@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "PATCH"])
def tracking_project(
    request: HttpRequest, company_id: int, project_id: UUID
) -> JsonResponse:
    return project_response(request, company_id, project_id)


def project_response(
    request: HttpRequest, company_id: int, project_id: UUID | None
) -> JsonResponse:
    method = "GET" if request.method == "HEAD" else request.method
    write = method in ("POST", "PATCH")
    company = get_tracking_company(request, company_id, write=write)
    if isinstance(company, JsonResponse):
        return company
    if write and request.content_type != "application/json":
        return JsonResponse({"detail": "Expected application/json."}, status=415)

    try:
        token = issue_company_token(
            company, PROJECTS_WRITE_SCOPE if write else PROJECTS_READ_SCOPE
        )
    except ValueError:
        return JsonResponse({"detail": "Tracker integration unavailable."}, status=503)

    try:
        result = request_tracking_projects(
            settings.TRACKER_BASE_URL,
            token=token,
            method=method,
            project_id=project_id,
            body=request.body if write else None,
        )
    except httpx2.TimeoutException:
        return JsonResponse({"detail": "Tracker request timed out."}, status=504)
    except httpx2.HTTPStatusError as exc:
        return project_error(exc.response, method)
    except httpx2.HTTPError, httpx2.InvalidURL, TrackerResponseError:
        return JsonResponse({"detail": "Tracker request failed."}, status=502)

    projects = result if isinstance(result, list) else [result]
    if any(
        (project.tenant_id, project.company_id) != (company.tenant_id, company.id)
        for project in projects
    ):
        return JsonResponse({"detail": "Project not found."}, status=404)
    if isinstance(result, list):
        return JsonResponse(
            [project.model_dump(mode="json") for project in result], safe=False
        )
    if method == "POST":
        location = reverse("company-tracking-project", args=[company.id, result.id])
        return JsonResponse(
            result.model_dump(mode="json"), status=201, headers={"Location": location}
        )
    return JsonResponse(result.model_dump(mode="json"))


def project_error(upstream: httpx2.Response, method: str) -> JsonResponse:
    if upstream.status_code == 404:
        return JsonResponse({"detail": "Project not found."}, status=404)
    if upstream.status_code == 422 and method in ("POST", "PATCH"):
        return JsonResponse({"detail": "Invalid project settings."}, status=422)
    if upstream.status_code == 409:
        if method == "POST":
            return JsonResponse(
                {"detail": "A project already exists for this company and catalog."},
                status=409,
            )
        if method == "PATCH":
            try:
                version = CONFIG_VERSION.validate_python(
                    upstream.json()["current_version"]
                )
            except ValueError, TypeError, KeyError:
                pass
            else:
                return JsonResponse(
                    {"detail": "Project version conflict.", "current_version": version},
                    status=409,
                )
    return JsonResponse({"detail": "Tracker request failed."}, status=502)
