import re
from uuid import UUID

from django.http import HttpRequest, JsonResponse
from pydantic import ValidationError

from apps.monolith.integrations.tracker.client import TrackerClient
from apps.tracker_contract.runs import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENCY_PATTERN,
    MAX_IDEMPOTENCY_LENGTH,
)

from ..access import get_tracking_company
from ..http import MonitoringView, MonitoringWriteView
from .schemas import ManualRunRequest
from .service import InvalidLocationSelection, submit_runs


def history_query(request: HttpRequest) -> dict[str, str]:
    return {
        name: request.GET[name] for name in ("limit", "cursor") if name in request.GET
    }


class RunCollectionView(MonitoringWriteView):
    http_method_names = ["get", "post"]

    def get(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        page = TrackerClient(company.tenant_id, company.id).list_company_runs(
            history_query(request)
        )
        return JsonResponse(page.model_dump(mode="json"))

    def post(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=True)
        key = request.headers.get(IDEMPOTENCY_HEADER, "")
        if len(key) > MAX_IDEMPOTENCY_LENGTH or not re.fullmatch(
            IDEMPOTENCY_PATTERN, key
        ):
            return JsonResponse({"detail": "Invalid Idempotency-Key."}, status=422)
        if request.content_type != "application/json":
            return JsonResponse({"detail": "Expected application/json."}, status=415)
        try:
            selection = ManualRunRequest.model_validate_json(request.body)
        except ValidationError:
            return JsonResponse(
                {"detail": "Invalid catalogs or location_ids."}, status=422
            )
        try:
            receipt = submit_runs(company, selection, key)
        except InvalidLocationSelection:
            return JsonResponse(
                {"detail": "Select active branches of this company."}, status=422
            )
        except ValidationError:
            return JsonResponse(
                {"detail": "Invalid branch coordinates or listings."}, status=422
            )
        return JsonResponse(receipt.model_dump(mode="json"), status=202)


class ProjectRunHistoryView(MonitoringView):
    http_method_names = ["get"]

    def get(
        self, request: HttpRequest, company_id: int, project_id: UUID
    ) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        page = TrackerClient(company.tenant_id, company.id).list_project_runs(
            project_id, history_query(request)
        )
        return JsonResponse(page.model_dump(mode="json"))


class RunDetailView(MonitoringView):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        run = TrackerClient(company.tenant_id, company.id).get_run(run_id)
        return JsonResponse(run.model_dump(mode="json"))


class RunSummaryView(MonitoringView):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        report = TrackerClient(company.tenant_id, company.id).get_run_summary(run_id)
        return JsonResponse(report.model_dump(mode="json"))


class RunGridView(MonitoringView):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
        company = get_tracking_company(request.user, company_id, write=False)
        report = TrackerClient(company.tenant_id, company.id).get_run_grid(run_id)
        return JsonResponse(report.model_dump(mode="json"))
