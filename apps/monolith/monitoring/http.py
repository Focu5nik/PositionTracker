from collections.abc import Callable

from django.db import transaction
from django.utils.decorators import method_decorator
from django.utils.http import parse_header_parameters
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from rest_framework.exceptions import NotAuthenticated
from rest_framework.parsers import JSONParser
from rest_framework.permissions import SAFE_METHODS
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.monolith.integrations.tracker.client import TrackerClient

from .access import AuthenticationRequired, get_tracking_company
from .api import error_details

type ExceptionHandler = Callable[[Exception, dict[str, object]], Response | None]


def is_json(request: Request) -> bool:
    media_type: str
    media_type, _ = parse_header_parameters(request.content_type)
    return media_type == "application/json"


def get_company_tracker(request: Request, company_id: int) -> TrackerClient:
    company = get_tracking_company(
        request.user, company_id, write=request.method not in SAFE_METHODS
    )
    return TrackerClient(company.tenant_id, company.id)


@method_decorator(
    [transaction.non_atomic_requests, csrf_protect, never_cache], name="dispatch"
)
class MonitoringAPIView(APIView):
    renderer_classes = [JSONRenderer]
    parser_classes = [JSONParser]

    def get_exception_handler(self) -> ExceptionHandler:
        fallback: ExceptionHandler = super().get_exception_handler()

        def handle(exc: Exception, context: dict[str, object]) -> Response | None:
            if isinstance(exc, NotAuthenticated):
                exc = AuthenticationRequired()
            details = error_details(exc)
            if details is None:
                return fallback(exc, context)
            data, status = details
            return Response(data, status=status)

        return handle
