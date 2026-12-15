from datetime import UTC, datetime

from pydantic import ValidationError

from apps.monolith.catalog.reads import active_locations_with_listings
from apps.monolith.integrations.tracker.client import TrackerClient
from apps.tracker_contract.runs import RunBatchReceipt, RunCommand, RunLocationInput

from ..access import TrackingCompany
from .schemas import ManualRunRequest


class InvalidLocationSelection(Exception):
    pass


class InvalidLocationData(Exception):
    pass


def submit_runs(
    company: TrackingCompany,
    selection: ManualRunRequest,
    key: str,
) -> RunBatchReceipt:
    locations = active_locations_with_listings(
        tenant_id=company.tenant_id,
        company_id=company.id,
        catalogs=selection.catalogs,
        location_ids=selection.location_ids,
    )
    if not locations or (
        selection.location_ids is not None
        and len(locations) != len(selection.location_ids)
    ):
        raise InvalidLocationSelection
    try:
        command = RunCommand(
            scheduled_at=datetime.now(UTC),
            catalogs=selection.catalogs,
            locations=[
                RunLocationInput(
                    location_id=location.id,
                    latitude=format(location.latitude, "f"),
                    longitude=format(location.longitude, "f"),
                    listings=location.listings,
                )
                for location in locations
            ],
        )
    except ValidationError as exc:
        raise InvalidLocationData from exc
    return TrackerClient(company.tenant_id, company.id).submit_runs(command, key)
