from dataclasses import dataclass

from django.conf import settings
from django.db.models import QuerySet
from django.http import HttpRequest, JsonResponse

from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker_contract import MAX_TENANT_ID

from .models import Company, Membership


def member_companies(user_id: int) -> QuerySet[Company]:
    return Company.objects.filter(tenant__membership__user_id=user_id)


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
    company = (
        member_companies(request.user.pk)
        .filter(pk=company_id)
        .values_list("tenant_id", "tenant__tracker_enabled", "tenant__membership__role")
        .first()
    )
    if company is None:
        return JsonResponse({"detail": "Company not found."}, status=404)
    tenant_id, enabled, role = company
    if not enabled:
        return JsonResponse({"detail": "Tracker is disabled."}, status=403)
    if write and role != Membership.Role.OWNER:
        return JsonResponse({"detail": "Company not found."}, status=404)
    return TrackingCompany(company_id, tenant_id)


def issue_company_token(company: TrackingCompany, scope: str) -> str:
    return issue_tracker_token(
        tenant_id=company.tenant_id,
        company_id=company.id,
        scopes=[scope],
        private_key_pem=settings.TRACKER_PRIVATE_KEY,
    )
