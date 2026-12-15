from dataclasses import dataclass

from django.contrib.auth.models import AnonymousUser, User

from apps.monolith.catalog.reads import company_membership
from apps.tracker_contract.auth import MAX_TENANT_ID


@dataclass(frozen=True)
class TrackingCompany:
    id: int
    tenant_id: int


class AuthenticationRequired(Exception):
    pass


class CompanyNotFound(Exception):
    pass


class TrackerDisabled(Exception):
    pass


def get_tracking_company(
    user: User | AnonymousUser, company_id: int, *, write: bool
) -> TrackingCompany:
    if not user.is_authenticated:
        raise AuthenticationRequired
    if not 0 < company_id <= MAX_TENANT_ID:
        raise CompanyNotFound
    membership = company_membership(user.pk, company_id)
    if membership is None:
        raise CompanyNotFound
    if not membership.tracker_enabled:
        raise TrackerDisabled
    if write and not membership.is_owner:
        raise CompanyNotFound
    return TrackingCompany(company_id, membership.tenant_id)
