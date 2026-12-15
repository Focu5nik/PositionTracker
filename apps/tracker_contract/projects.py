from uuid import UUID

from pydantic import BaseModel, ConfigDict

from .catalog import CatalogCode, CatalogId

PROJECTS_PATH = "/api/v1/projects"


class ProjectGrid(BaseModel):
    model_config = ConfigDict(extra="forbid")
    size: int
    radius_m: int


class ProjectRead(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: UUID
    tenant_id: CatalogId
    company_id: CatalogId
    catalog_code: CatalogCode
    config_version: CatalogId
    keywords: list[str]
    grid: ProjectGrid
