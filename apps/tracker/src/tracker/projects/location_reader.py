from functools import cache
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from .schemas import CatalogId, Latitude, Longitude


class CatalogLocation(BaseModel):
    model_config = ConfigDict(frozen=True)
    location_id: CatalogId
    latitude: Latitude
    longitude: Longitude
    external_place_id: Annotated[str, StringConstraints(min_length=1, max_length=255)]
    version: CatalogId


class CatalogCompany(BaseModel):
    tenant_id: CatalogId
    company_id: CatalogId
    locations: list[CatalogLocation]


class UnknownProjectLocation(Exception):
    pass


class MonolithLocationReader:
    def __init__(self, company: CatalogCompany) -> None:
        self.tenant_id = company.tenant_id
        self.company_id = company.company_id
        self.locations = {
            location.location_id: location for location in company.locations
        }

    def resolve(
        self, tenant_id: int, company_id: int, location_ids: list[int]
    ) -> list[CatalogLocation]:
        if (tenant_id, company_id) != (self.tenant_id, self.company_id):
            raise UnknownProjectLocation
        try:
            return [self.locations[location_id] for location_id in location_ids]
        except KeyError:
            raise UnknownProjectLocation from None


@cache
def get_location_reader() -> MonolithLocationReader:
    path = Path(__file__).resolve().parents[5] / "fixtures" / "companies.json"
    return MonolithLocationReader(CatalogCompany.model_validate_json(path.read_bytes()))
