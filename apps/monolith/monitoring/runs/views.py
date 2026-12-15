import re
from uuid import UUID

from django.http import HttpRequest, JsonResponse
from pydantic import ValidationError

from apps.monolith.integrations.tracker.client import (
    TrackerClient,
    TrackerCompanyMismatch,
)
from apps.monolith.integrations.tracker.responses import tracker_error_response
from apps.monolith.integrations.tracker.transport import (
    TrackerError,
    TrackerStatusError,
)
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


def run_read_error(error: TrackerError, *, history: bool = False) -> JsonResponse:
    if isinstance(error, TrackerCompanyMismatch) or (
        isinstance(error, TrackerStatusError) and error.response.status_code == 404
    ):
        return JsonResponse({"detail": "Resource not found."}, status=404)
    if (
        history
        and isinstance(error, TrackerStatusError)
        and error.response.status_code == 422
    ):
        return JsonResponse({"detail": "Invalid history pagination."}, status=422)
    return tracker_error_response(error)


def run_submission_error(error: TrackerError) -> JsonResponse:
    if isinstance(error, TrackerStatusError):
        if error.response.status_code == 409:
            return JsonResponse(
                {"detail": "Idempotency key already used with different catalogs."},
                status=409,
            )
        if error.response.status_code == 404:
            return JsonResponse(
                {"detail": "A selected catalog has no Tracker project."}, status=404
            )
    return tracker_error_response(error)


class RunCollectionView(MonitoringWriteView):
    http_method_names = ["get", "post"]

    def get(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            page = TrackerClient(company.tenant_id, company.id).list_company_runs(
                history_query(request)
            )
        except TrackerError as error:
            return run_read_error(error, history=True)
        return JsonResponse(page.model_dump(mode="json"))

    def post(self, request: HttpRequest, company_id: int) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=True)
        if isinstance(company, JsonResponse):
            return company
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
        except TrackerError as error:
            return run_submission_error(error)
        return JsonResponse(receipt.model_dump(mode="json"), status=202)


class ProjectRunHistoryView(MonitoringView):
    http_method_names = ["get"]

    def get(
        self, request: HttpRequest, company_id: int, project_id: UUID
    ) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            page = TrackerClient(company.tenant_id, company.id).list_project_runs(
                project_id, history_query(request)
            )
        except TrackerError as error:
            return run_read_error(error, history=True)
        return JsonResponse(page.model_dump(mode="json"))


class RunDetailView(MonitoringView):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            run = TrackerClient(company.tenant_id, company.id).get_run(run_id)
        except TrackerError as error:
            return run_read_error(error)
        return JsonResponse(run.model_dump(mode="json"))


class RunSummaryView(MonitoringView):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            report = TrackerClient(company.tenant_id, company.id).get_run_summary(
                run_id
            )
        except TrackerError as error:
            return run_read_error(error)
        return JsonResponse(report.model_dump(mode="json"))


class RunGridView(MonitoringView):
    http_method_names = ["get"]

    def get(self, request: HttpRequest, company_id: int, run_id: UUID) -> JsonResponse:
        company = get_tracking_company(request, company_id, write=False)
        if isinstance(company, JsonResponse):
            return company
        try:
            report = TrackerClient(company.tenant_id, company.id).get_run_grid(run_id)
        except TrackerError as error:
            return run_read_error(error)
        return JsonResponse(report.model_dump(mode="json"))
