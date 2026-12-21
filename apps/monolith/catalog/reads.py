from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Exists, FilteredRelation, OuterRef, Q, QuerySet, Subquery

from apps.tracker_contract.catalog import CatalogCode

from .models import Company, Location, LocationListing, Membership


@dataclass(frozen=True)
class CompanyMembership:
    tenant_id: int
    tracker_enabled: bool
    is_owner: bool


def member_companies(user_id: int) -> QuerySet[Company]:
    return Company.objects.filter(tenant__membership__user_id=user_id)


def companies_with_ownership(user_id: int) -> QuerySet[Company]:
    ownership = Membership.objects.filter(
        user_id=user_id, tenant_id=OuterRef("tenant_id"), role=Membership.Role.OWNER
    )
    return member_companies(user_id).annotate(is_owner=Exists(ownership))


def member_locations_with_listing(user_id: int) -> QuerySet[Location]:
    place = LocationListing.objects.filter(
        location_id=OuterRef("pk"), catalog_code=CatalogCode.FAKE_MAPS
    ).values("external_place_id")
    return (
        Location.objects.filter(company__in=member_companies(user_id))
        .annotate(fake_external_place_id=Subquery(place))
        .prefetch_related("listings")
    )


def company_membership(user_id: int, company_id: int) -> CompanyMembership | None:
    row = (
        member_companies(user_id)
        .filter(pk=company_id)
        .values_list("tenant_id", "tenant__tracker_enabled", "tenant__membership__role")
        .first()
    )
    if row is None:
        return None
    tenant_id, enabled, role = row
    return CompanyMembership(tenant_id, enabled, role == Membership.Role.OWNER)


def is_tenant_member(user_id: int, tenant_id: int) -> bool:
    return bool(
        Membership.objects.filter(user_id=user_id, tenant_id=tenant_id).exists()
    )


@dataclass(frozen=True)
class TrackingLocation:
    id: int
    latitude: Decimal
    longitude: Decimal
    listings: dict[CatalogCode, str]


def active_locations_with_listings(
    *,
    tenant_id: int,
    company_id: int,
    catalogs: list[CatalogCode],
    location_ids: list[int] | None,
) -> list[TrackingLocation]:
    locations = Location.objects.filter(
        company_id=company_id, company__tenant_id=tenant_id, is_active=True
    )
    if location_ids is not None:
        locations = locations.filter(pk__in=location_ids)
    rows = (
        locations.annotate(
            selected_listing=FilteredRelation(
                "listings", condition=Q(listings__catalog_code__in=catalogs)
            )
        )
        .order_by("pk")
        .values_list(
            "pk",
            "latitude",
            "longitude",
            "selected_listing__catalog_code",
            "selected_listing__external_place_id",
        )
    )
    selected: dict[int, TrackingLocation] = {}
    for location_id, latitude, longitude, code, place_id in rows:
        if location_id not in selected:
            selected[location_id] = TrackingLocation(
                location_id, latitude, longitude, {}
            )
        if code is not None:
            selected[location_id].listings[CatalogCode(code)] = place_id
    return list(selected.values())
