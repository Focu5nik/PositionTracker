import re
from datetime import UTC, datetime

import httpx2
from django.conf import settings
from django.db import transaction
from django.db.models import FilteredRelation, Q
from django.http import HttpRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from pydantic import ValidationError

from apps.monolith.tracker_client import TrackerResponseError, submit_tracking_runs
from apps.monolith.tracker_tokens import issue_tracker_token
from apps.tracker_contract import (
    IDEMPOTENCY_HEADER,
    IDEMPOTENCY_PATTERN,
    MAX_IDEMPOTENCY_LENGTH,
    MAX_TENANT_ID,
    RUNS_WRITE_SCOPE,
    CatalogCode,
    ManualRunRequest,
    RunCommand,
    RunLocationInput,
)

from .models import Company, Location, Membership


@transaction.non_atomic_requests
@never_cache
@csrf_protect
@require_POST
def start_tracking_runs(request: HttpRequest, company_id: int) -> JsonResponse:
    if not request.user.is_authenticated:
        return JsonResponse({"detail": "Authentication required."}, status=403)
    company = (
        Company.objects.filter(
            pk=company_id,
            tenant__membership__user_id=request.user.pk,
            tenant__membership__role=Membership.Role.OWNER,
        ).first()
        if 0 < company_id <= MAX_TENANT_ID
        else None
    )
    if company is None:
        return JsonResponse({"detail": "Company not found."}, status=404)

    key = request.headers.get(IDEMPOTENCY_HEADER, "")
    if len(key) > MAX_IDEMPOTENCY_LENGTH or not re.fullmatch(IDEMPOTENCY_PATTERN, key):
        return JsonResponse({"detail": "Invalid Idempotency-Key."}, status=422)
    if request.content_type != "application/json":
        return JsonResponse({"detail": "Expected application/json."}, status=415)
    try:
        data = ManualRunRequest.model_validate_json(request.body)
    except ValidationError:
        return JsonResponse({"detail": "Invalid catalogs or location_ids."}, status=422)

    locations = Location.objects.filter(company_id=company.id, is_active=True)
    if data.location_ids is not None:
        locations = locations.filter(pk__in=data.location_ids)
    rows = (
        locations.filter(company__tenant_id=company.tenant_id)
        .annotate(
            selected_listing=FilteredRelation(
                "listings",
                condition=Q(listings__catalog_code__in=data.catalogs),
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
    coordinates = {}
    listings: dict[int, dict[CatalogCode, str]] = {}
    for location_id, lat, lon, code, place_id in rows:
        coordinates[location_id] = lat, lon
        selected = listings.setdefault(location_id, {})
        if code is not None:
            selected[CatalogCode(code)] = place_id
            
    if not coordinates or (
        data.location_ids is not None and len(coordinates) != len(data.location_ids)
    ):
        return JsonResponse(
            {"detail": "Select active branches of this company."}, status=422
        )

    try:
        command = RunCommand(
            company_id=company.id,
            scheduled_at=datetime.now(UTC),
            catalogs=data.catalogs,
            locations=[
                RunLocationInput(
                    location_id=location_id,
                    latitude=format(lat, "f"),
                    longitude=format(lon, "f"),
                    listings=listings[location_id],
                )
                for location_id, (lat, lon) in coordinates.items()
            ],
        )
    except ValidationError:
        return JsonResponse(
            {"detail": "Invalid branch coordinates or listings."}, status=422
        )

    try:
        token = issue_tracker_token(
            tenant_id=company.tenant_id,
            scopes=[RUNS_WRITE_SCOPE],
            private_key_pem=settings.TRACKER_PRIVATE_KEY,
        )
    except ValueError:
        return JsonResponse({"detail": "Tracker integration unavailable."}, status=503)

    try:
        result = submit_tracking_runs(
            settings.TRACKER_BASE_URL, token=token, key=key, command=command
        )
    except httpx2.TimeoutException:
        return JsonResponse({"detail": "Tracker request timed out."}, status=504)
    except httpx2.HTTPStatusError as exc:
        if exc.response.status_code == 409:
            return JsonResponse(
                {"detail": "Idempotency key already used with different catalogs."},
                status=409,
            )
        if exc.response.status_code == 404:
            return JsonResponse(
                {"detail": "A selected catalog has no Tracker project."}, status=404
            )
        return JsonResponse({"detail": "Tracker request failed."}, status=502)
    except httpx2.HTTPError, httpx2.InvalidURL, TrackerResponseError:
        return JsonResponse({"detail": "Tracker request failed."}, status=502)

    return JsonResponse(result.model_dump(mode="json"), status=202)
