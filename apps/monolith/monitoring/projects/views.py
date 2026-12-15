from uuid import UUID

from django.http import HttpRequest, JsonResponse
from django.urls import reverse
from pydantic import TypeAdapter

from apps.monolith.integrations.tracker.client import (
    TrackerClient,
    TrackerCompanyMismatch,
)
from apps.monolith.integrations.tracker.responses import tracker_error_response
from apps.monolith.integrations.tracker.transport import (
    TrackerError,
    TrackerStatusError,
)
from apps.tracker_contract.catalog import CatalogId

from ..access import get_tracking_company
from ..http import MonitoringWriteView

CONFIG_VERSION = TypeAdapter(CatalogId)


def project_error(error: TrackerError) -> JsonResponse:
    if isinstance(error, TrackerCompanyMismatch) or (
        isinstance(error, TrackerStatusError) and error.response.status_code == 404
    ):
        return JsonResponse({"detail": "Project not found."}, status=404)
    return tracker_error_response(error)


def invalid_settings() -> JsonResponse:
    return JsonResponse({"detail": "Invalid project settings."}, status=422)


def patch_conflict(error: TrackerStatusError) -> JsonResponse:
    try:
        version = CONFIG_VERSION.validate_python(
            error.response.json()["current_version"]
        )
    except ValueError, TypeError, KeyError:
        return tracker_error_response(error)
    return JsonResponse(
        {"detail": "Project version conflict.", "current_version": version},
        status=409,
    )


class ProjectCollectionView(MonitoringWriteView):
    http_method_names = ["get", "head", "post"]

    def get(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            projects = TrackerClient(company.tenant_id, company.id).list_projects()
        except TrackerError as error:
            return project_error(error)
        return JsonResponse(
            [project.model_dump(mode="json") for project in projects], safe=False
        )

    def post(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=True)
        if isinstance(company, JsonResponse):
            return company
        if request.content_type != "application/json":
            return JsonResponse({"detail": "Expected application/json."}, status=415)
        try:
            project = TrackerClient(company.tenant_id, company.id).create_project(
                request.body
            )
        except TrackerStatusError as error:
            if error.response.status_code == 409:
                return JsonResponse(
                    {
                        "detail": "A project already exists for this company and catalog."
                    },
                    status=409,
                )
            if error.response.status_code == 422:
                return invalid_settings()
            return project_error(error)
        except TrackerError as error:
            return project_error(error)
        location = reverse("company-tracking-project", args=[company.id, project.id])
        return JsonResponse(
            project.model_dump(mode="json"), status=201, headers={"Location": location}
        )


class ProjectDetailView(MonitoringWriteView):
    http_method_names = ["get", "head", "patch"]

    def get(
        self, request: HttpRequest, company_id: int, project_id: UUID
    ) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            project = TrackerClient(company.tenant_id, company.id).get_project(
                project_id
            )
        except TrackerError as error:
            return project_error(error)
        return JsonResponse(project.model_dump(mode="json"))

    def patch(
        self, request: HttpRequest, company_id: int, project_id: UUID
    ) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=True)
        if isinstance(company, JsonResponse):
            return company
        if request.content_type != "application/json":
            return JsonResponse({"detail": "Expected application/json."}, status=415)
        try:
            project = TrackerClient(company.tenant_id, company.id).update_project(
                project_id, request.body
            )
        except TrackerStatusError as error:
            if error.response.status_code == 409:
                return patch_conflict(error)
            if error.response.status_code == 422:
                return invalid_settings()
            return project_error(error)
        except TrackerError as error:
            return project_error(error)
        return JsonResponse(project.model_dump(mode="json"))
