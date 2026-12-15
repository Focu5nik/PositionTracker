from pydantic import BaseModel

DEV_ISSUER = "positiontracker-dev"
SIGNING_ALGORITHM = "RS256"
MIN_RSA_KEY_BITS = 2048
TRACKER_AUDIENCE = "positiontracker-tracker"
MONOLITH_SERVICE = "positiontracker-monolith"
INTERNAL_API_PREFIX = "/internal/v1"
WHOAMI_SCOPE = "tracker:whoami"
PROJECTS_READ_SCOPE = "tracker:projects:read"
PROJECTS_WRITE_SCOPE = "tracker:projects:write"
RUNS_WRITE_SCOPE = "tracker:runs:write"
MAX_TENANT_ID = 2**63 - 1


class Identity(BaseModel):
    service: str
    tenant_id: int
    scopes: list[str]
    database: str
