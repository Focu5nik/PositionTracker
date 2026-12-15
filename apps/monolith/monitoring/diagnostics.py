from django.conf import settings
from rest_framework.exceptions import NotFound
from rest_framework.request import Request
from rest_framework.response import Response

from apps.monolith.catalog.reads import is_tenant_member
from apps.monolith.integrations.tracker.client import TrackerClient
from apps.tracker_contract.auth import MAX_TENANT_ID

from .http import MonitoringAPIView


class TrackerIdentityView(MonitoringAPIView):
    def initial(self, request: Request, *args: object, **kwargs: object) -> None:
        if not settings.TRACKER_ENABLE_DEV_WHOAMI:
            raise NotFound("Not found.")
        super().initial(request, *args, **kwargs)

    def get(self, request: Request, tenant_id: int) -> Response:
        if not 0 < tenant_id <= MAX_TENANT_ID or not is_tenant_member(
            request.user.pk, tenant_id
        ):
            raise NotFound("Not found.")
        identity = TrackerClient(tenant_id).get_identity()
        return Response(identity.model_dump(mode="json"))
