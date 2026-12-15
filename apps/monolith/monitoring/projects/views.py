from uuid import UUID

from django.http import HttpRequest, JsonResponse
from django.urls import reverse

from apps.monolith.integrations.tracker.client import TrackerClient

from ..access import get_tracking_company
from ..http import MonitoringWriteView


class ProjectCollectionView(MonitoringWriteView):
    http_method_names = ["get", "head", "post"]

    def get(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        projects = TrackerClient(company.tenant_id, company.id).list_projects()
        return JsonResponse(
            [project.model_dump(mode="json") for project in projects], safe=False
        )

    def post(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=True)
        if request.content_type != "application/json":
            return JsonResponse({"detail": "Expected application/json."}, status=415)
        project = TrackerClient(company.tenant_id, company.id).create_project(
            request.body
        )
        location = reverse("company-tracking-project", args=[company.id, project.id])
        return JsonResponse(
            project.model_dump(mode="json"), status=201, headers={"Location": location}
        )


class ProjectDetailView(MonitoringWriteView):
    http_method_names = ["get", "head", "patch"]

    def get(
        self, request: HttpRequest, company_id: int, project_id: UUID
    ) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        project = TrackerClient(company.tenant_id, company.id).get_project(project_id)
        return JsonResponse(project.model_dump(mode="json"))

    def patch(
        self, request: HttpRequest, company_id: int, project_id: UUID
    ) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=True)
        if request.content_type != "application/json":
            return JsonResponse({"detail": "Expected application/json."}, status=415)
        project = TrackerClient(company.tenant_id, company.id).update_project(
            project_id, request.body
        )
        return JsonResponse(project.model_dump(mode="json"))
