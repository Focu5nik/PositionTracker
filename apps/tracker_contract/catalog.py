from enum import StrEnum
from typing import Annotated

from pydantic import Field

from .auth import MAX_TENANT_ID

CatalogId = Annotated[int, Field(strict=True, gt=0, le=MAX_TENANT_ID)]


class CatalogCode(StrEnum):
    FAKE_MAPS = "fake_maps"
    FAKE_DIRECTORY = "fake_directory"
    FAKE_CATALOG_3 = "fake_catalog_3"
