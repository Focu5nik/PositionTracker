from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from apps.tracker_contract.catalog import CatalogId
from apps.tracker_contract.runs import Catalogs
from apps.tracker_contract.validation import require_unique

LocationIds = Annotated[
    list[CatalogId], Field(min_length=1), AfterValidator(require_unique)
]


class ManualRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalogs: Catalogs
    location_ids: LocationIds | None = None

    @model_validator(mode="after")
    def require_non_null_location_ids(self) -> ManualRunRequest:
        if "location_ids" in self.model_fields_set and self.location_ids is None:
            raise ValueError("location_ids must be a nonempty list when provided")
        return self
