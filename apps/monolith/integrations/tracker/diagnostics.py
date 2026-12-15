from django.conf import settings
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

from apps.monolith.catalog.reads import is_tenant_member
from apps.monolith.monitoring.api import error_response
from apps.tracker_contract.auth import MAX_TENANT_ID

from .client import TrackerClient
from .exceptions import TrackerError


@never_cache
@require_safe
def get_tracker_identity(request: HttpRequest, tenant_id: int) -> JsonResponse:
    if not settings.TRACKER_ENABLE_DEV_WHOAMI:
        return JsonResponse({"detail": "Not found."}, status=404)
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    if not 0 < tenant_id <= MAX_TENANT_ID or not is_tenant_member(
        request.user.pk, tenant_id
    ):
        return JsonResponse({"detail": "Not found."}, status=404)
    try:
        identity = TrackerClient(tenant_id).get_identity()
    except TrackerError as error:
        return error_response(error)
    return JsonResponse(identity.model_dump())
