from uuid import UUID

from django.urls import reverse
from rest_framework.request import Request
from rest_framework.response import Response

from ..http import MonitoringAPIView, get_company_tracker, is_json


class ProjectCollectionView(MonitoringAPIView):
    def get(self, request: Request, company_id: int) -> Response:
        tracker = get_company_tracker(request, company_id)
        projects = tracker.list_projects()
        return Response([project.model_dump(mode="json") for project in projects])

    def post(self, request: Request, company_id: int) -> Response:
        tracker = get_company_tracker(request, company_id)
        if not is_json(request):
            return Response({"detail": "Expected application/json."}, status=415)
        project = tracker.create_project(request.body)
        location = reverse("company-tracking-project", args=[company_id, project.id])
        return Response(
            project.model_dump(mode="json"), status=201, headers={"Location": location}
        )


class ProjectDetailView(MonitoringAPIView):
    def get(self, request: Request, company_id: int, project_id: UUID) -> Response:
        tracker = get_company_tracker(request, company_id)
        project = tracker.get_project(project_id)
        return Response(project.model_dump(mode="json"))

    def patch(self, request: Request, company_id: int, project_id: UUID) -> Response:
        tracker = get_company_tracker(request, company_id)
        if not is_json(request):
            return Response({"detail": "Expected application/json."}, status=415)
        project = tracker.update_project(project_id, request.body)
        return Response(project.model_dump(mode="json"))
