from enum import StrEnum
from typing import Annotated

from pydantic import Field

from .auth import MAX_TENANT_ID

CatalogId = Annotated[int, Field(strict=True, gt=0, le=MAX_TENANT_ID)]


class CatalogCode(StrEnum):
    FAKE_MAPS = "fake_maps"
    YANDEX_MAPS = "yandex_maps"
    TWO_GIS_MAPS = "2gis_maps"
