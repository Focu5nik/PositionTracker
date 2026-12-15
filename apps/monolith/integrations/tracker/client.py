from dataclasses import dataclass
from uuid import UUID

import httpx2
from django.conf import settings
from pydantic import BaseModel, RootModel, TypeAdapter

from apps.tracker_contract.auth import (
    INTERNAL_API_PREFIX,
    MONOLITH_SERVICE,
    PROJECTS_READ_SCOPE,
    PROJECTS_WRITE_SCOPE,
    RUNS_WRITE_SCOPE,
    WHOAMI_SCOPE,
    Identity,
)
from apps.tracker_contract.catalog import CatalogId
from apps.tracker_contract.projects import PROJECTS_PATH, ProjectRead
from apps.tracker_contract.reporting import RunGridReport, RunSummary
from apps.tracker_contract.runs import (
    INTERNAL_RUNS_PATH,
    RUNS_PATH,
    CompanyRunHistoryPage,
    RunBatchReceipt,
    RunCommand,
    RunHistoryPage,
    RunRead,
)

from .exceptions import (
    IdempotencyKeyConflict,
    InvalidHistoryPagination,
    InvalidProjectSettings,
    MissingCatalogProject,
    ProjectAlreadyExists,
    ProjectNotFound,
    ProjectVersionConflict,
    RunResourceNotFound,
    TrackerConfigurationError,
    TrackerError,
)
from .tokens import issue_tracker_token
from .transport import request_tracker

CONFIG_VERSION = TypeAdapter(CatalogId)


class ProjectList(RootModel[list[ProjectRead]]):
    pass


def decode[Result: BaseModel](
    response: httpx2.Response, schema: type[Result], *, expected_status: int = 200
) -> Result:
    if response.status_code != expected_status:
        raise TrackerError("Unexpected Tracker response status")
    try:
        return schema.model_validate_json(response.content, strict=True)
    except ValueError:
        raise TrackerError("Invalid Tracker response") from None


def check_resource_id(actual: UUID, expected: UUID) -> None:
    if actual != expected:
        raise TrackerError("Unexpected Tracker resource ID")


@dataclass(frozen=True)
class TrackerClient:
    tenant_id: int
    company_id: int | None = None

    def _request(
        self,
        method: str,
        path: str,
        *,
        scope: str,
        retry_on_timeout: bool = False,
        body: bytes | None = None,
        params: dict[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> httpx2.Response:
        try:
            token = issue_tracker_token(
                tenant_id=self.tenant_id,
                company_id=self.company_id,
                scopes=[scope],
                private_key_pem=settings.TRACKER_PRIVATE_KEY,
            )
        except ValueError:
            raise TrackerConfigurationError from None
        return request_tracker(
            settings.TRACKER_BASE_URL,
            path,
            token=token,
            method=method,
            retry_on_timeout=retry_on_timeout,
            body=body,
            params=params,
            idempotency_key=idempotency_key,
        )

    def _check_run_company(self, company_id: int) -> None:
        if company_id != self.company_id:
            raise RunResourceNotFound

    def _check_project(self, project: ProjectRead) -> None:
        if project.company_id != self.company_id or project.tenant_id != self.tenant_id:
            raise ProjectNotFound

    def _decode_project(
        self,
        response: httpx2.Response,
        *,
        project_id: UUID | None = None,
        expected_status: int = 200,
    ) -> ProjectRead:
        if response.status_code == 404:
            raise ProjectNotFound
        project = decode(response, ProjectRead, expected_status=expected_status)
        if project_id is not None:
            check_resource_id(project.id, project_id)
        self._check_project(project)
        return project

    def list_projects(self) -> list[ProjectRead]:
        response = self._request(
            "GET", PROJECTS_PATH, scope=PROJECTS_READ_SCOPE, retry_on_timeout=True
        )
        if response.status_code == 404:
            raise ProjectNotFound
        projects = decode(response, ProjectList).root
        for project in projects:
            self._check_project(project)
        return projects

    def get_project(self, project_id: UUID) -> ProjectRead:
        response = self._request(
            "GET",
            f"{PROJECTS_PATH}/{project_id}",
            scope=PROJECTS_READ_SCOPE,
            retry_on_timeout=True,
        )
        return self._decode_project(response, project_id=project_id)

    def create_project(self, body: bytes) -> ProjectRead:
        response = self._request(
            "POST",
            PROJECTS_PATH,
            scope=PROJECTS_WRITE_SCOPE,
            body=body,
        )
        if response.status_code == 409:
            raise ProjectAlreadyExists
        if response.status_code == 422:
            raise InvalidProjectSettings
        return self._decode_project(response, expected_status=201)

    def update_project(self, project_id: UUID, body: bytes) -> ProjectRead:
        response = self._request(
            "PATCH",
            f"{PROJECTS_PATH}/{project_id}",
            scope=PROJECTS_WRITE_SCOPE,
            body=body,
        )
        if response.status_code == 409:
            try:
                version = CONFIG_VERSION.validate_python(
                    response.json()["current_version"]
                )
            except ValueError, TypeError, KeyError, RecursionError:
                raise TrackerError("Invalid Tracker conflict response") from None
            raise ProjectVersionConflict(version)
        if response.status_code == 422:
            raise InvalidProjectSettings
        return self._decode_project(response, project_id=project_id)

    def submit_runs(self, command: RunCommand, key: str) -> RunBatchReceipt:
        response = self._request(
            "POST",
            INTERNAL_RUNS_PATH,
            scope=RUNS_WRITE_SCOPE,
            retry_on_timeout=True,
            body=command.model_dump_json().encode(),
            idempotency_key=key,
        )
        if response.status_code == 409:
            raise IdempotencyKeyConflict
        if response.status_code == 404:
            raise MissingCatalogProject
        receipt = decode(response, RunBatchReceipt, expected_status=202)
        if [run.catalog_code for run in receipt.runs] != sorted(command.catalogs):
            raise TrackerError("Unexpected Tracker catalogs")
        return receipt

    def _read_run_resource[Result: BaseModel](
        self, path: str, schema: type[Result], *, params: dict[str, str] | None = None
    ) -> Result:
        response = self._request(
            "GET",
            path,
            scope=PROJECTS_READ_SCOPE,
            retry_on_timeout=True,
            params=params,
        )
        if response.status_code == 404:
            raise RunResourceNotFound
        if response.status_code == 422 and schema in (
            CompanyRunHistoryPage,
            RunHistoryPage,
        ):
            raise InvalidHistoryPagination
        return decode(response, schema)

    def list_company_runs(self, params: dict[str, str]) -> CompanyRunHistoryPage:
        result = self._read_run_resource(
            RUNS_PATH, CompanyRunHistoryPage, params=params
        )
        self._check_run_company(result.company_id)
        return result

    def list_project_runs(
        self, project_id: UUID, params: dict[str, str]
    ) -> RunHistoryPage:
        result = self._read_run_resource(
            f"{PROJECTS_PATH}/{project_id}/runs", RunHistoryPage, params=params
        )
        self._check_run_company(result.company_id)
        check_resource_id(result.project_id, project_id)
        return result

    def get_run(self, run_id: UUID) -> RunRead:
        result = self._read_run_resource(f"{RUNS_PATH}/{run_id}", RunRead)
        self._check_run_company(result.config.company_id)
        check_resource_id(result.run_id, run_id)
        return result

    def get_run_summary(self, run_id: UUID) -> RunSummary:
        result = self._read_run_resource(f"{RUNS_PATH}/{run_id}/summary", RunSummary)
        self._check_run_company(result.company_id)
        check_resource_id(result.run_id, run_id)
        return result

    def get_run_grid(self, run_id: UUID) -> RunGridReport:
        result = self._read_run_resource(f"{RUNS_PATH}/{run_id}/grid", RunGridReport)
        self._check_run_company(result.company_id)
        check_resource_id(result.run_id, run_id)
        return result

    def get_identity(self) -> Identity:
        response = self._request(
            "GET",
            f"{INTERNAL_API_PREFIX}/whoami",
            scope=WHOAMI_SCOPE,
        )
        if not response.is_success:
            raise TrackerError("Unexpected Tracker response status")
        try:
            identity = Identity.model_validate(response.json(), strict=True)
        except ValueError:
            raise TrackerError("Invalid Tracker response") from None
        if (identity.service, identity.tenant_id, identity.scopes) != (
            MONOLITH_SERVICE,
            self.tenant_id,
            [WHOAMI_SCOPE],
        ):
            raise TrackerError("Unexpected Tracker identity")
        return identity
