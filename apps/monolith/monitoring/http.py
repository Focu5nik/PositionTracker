from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from apps.monolith.integrations.tracker.exceptions import TrackerError

from .access import AuthenticationRequired, CompanyNotFound, TrackerDisabled
from .api import error_response


@method_decorator([transaction.non_atomic_requests, never_cache], name="dispatch")
class MonitoringView(View):
    def dispatch(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponse:
        try:
            return super().dispatch(request, *args, **kwargs)
        except (
            AuthenticationRequired,
            CompanyNotFound,
            TrackerDisabled,
            TrackerError,
        ) as error:
            return error_response(error)


@method_decorator(csrf_protect, name="dispatch")
class MonitoringWriteView(MonitoringView):
    pass
