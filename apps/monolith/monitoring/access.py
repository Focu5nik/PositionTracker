from dataclasses import dataclass

from django.http import HttpRequest, JsonResponse

from apps.monolith.catalog.reads import company_membership
from apps.tracker_contract.auth import MAX_TENANT_ID


@dataclass(frozen=True)
class TrackingCompany:
    id: int
    tenant_id: int


def get_tracking_company(
    request: HttpRequest, company_id: int, *, write: bool
) -> TrackingCompany | JsonResponse:
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    if not 0 < company_id <= MAX_TENANT_ID:
        return JsonResponse({"detail": "Company not found."}, status=404)
    membership = company_membership(request.user.pk, company_id)
    if membership is None:
        return JsonResponse({"detail": "Company not found."}, status=404)
    if not membership.tracker_enabled:
        return JsonResponse({"detail": "Tracker is disabled."}, status=403)
    if write and not membership.is_owner:
        return JsonResponse({"detail": "Company not found."}, status=404)
    return TrackingCompany(company_id, membership.tenant_id)
