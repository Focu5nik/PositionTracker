import re
from uuid import UUID

from pydantic import ValidationError
from rest_framework.request import Request
from rest_framework.response import Response

from apps.tracker_contract.runs import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENCY_PATTERN,
    MAX_IDEMPOTENCY_LENGTH,
    CompanyHistoryQuery,
)

from ..access import get_tracking_company
from ..http import MonitoringAPIView, get_company_tracker, is_json
from .schemas import ManualRunRequest
from .service import submit_runs


def history_query(request: Request, *, company: bool = False) -> dict[str, str]:
    names = CompanyHistoryQuery.model_fields if company else ("limit", "cursor")
    return {
        name: request.query_params[name]
        for name in names
        if name in request.query_params
    }


class RunCollectionView(MonitoringAPIView):
    http_method_names = ["get", "post", "options"]

    def get(self, request: Request, company_id: int) -> Response:
        tracker = get_company_tracker(request, company_id)
        page = tracker.list_company_runs(history_query(request, company=True))
        return Response(page.model_dump(mode="json"))

    def post(self, request: Request, company_id: int) -> Response:
        company = get_tracking_company(request.user, company_id, write=True)
        key = request.headers.get(IDEMPOTENCY_HEADER, "")
        if len(key) > MAX_IDEMPOTENCY_LENGTH or not re.fullmatch(
            IDEMPOTENCY_PATTERN, key
        ):
            return Response({"detail": "Invalid Idempotency-Key."}, status=422)
        if not is_json(request):
            return Response({"detail": "Expected application/json."}, status=415)
        try:
            selection = ManualRunRequest.model_validate_json(request.body)
        except ValidationError:
            return Response({"detail": "Invalid catalogs or location_ids."}, status=422)
        receipt = submit_runs(company, selection, key)
        return Response(receipt.model_dump(mode="json"), status=202)


class ProjectRunHistoryView(MonitoringAPIView):
    http_method_names = ["get", "options"]

    def get(self, request: Request, company_id: int, project_id: UUID) -> Response:
        tracker = get_company_tracker(request, company_id)
        page = tracker.list_project_runs(project_id, history_query(request))
        return Response(page.model_dump(mode="json"))


class RunDetailView(MonitoringAPIView):
    http_method_names = ["get", "options"]

    def get(self, request: Request, company_id: int, run_id: UUID) -> Response:
        tracker = get_company_tracker(request, company_id)
        run = tracker.get_run(run_id)
        return Response(run.model_dump(mode="json"))


class RunSummaryView(MonitoringAPIView):
    http_method_names = ["get", "options"]

    def get(self, request: Request, company_id: int, run_id: UUID) -> Response:
        tracker = get_company_tracker(request, company_id)
        report = tracker.get_run_summary(run_id)
        return Response(report.model_dump(mode="json"))


class RunGridView(MonitoringAPIView):
    http_method_names = ["get", "options"]

    def get(self, request: Request, company_id: int, run_id: UUID) -> Response:
        tracker = get_company_tracker(request, company_id)
        report = tracker.get_run_grid(run_id)
        return Response(report.model_dump(mode="json"))
