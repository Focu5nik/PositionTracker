from dataclasses import dataclass
from uuid import UUID

import httpx2
from django.conf import settings
from pydantic import BaseModel, RootModel

from apps.tracker_contract.auth import (
    INTERNAL_API_PREFIX,
    MONOLITH_SERVICE,
    PROJECTS_READ_SCOPE,
    PROJECTS_WRITE_SCOPE,
    RUNS_WRITE_SCOPE,
    WHOAMI_SCOPE,
    Identity,
)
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

from .tokens import issue_tracker_token
from .transport import TrackerError, request_tracker


class ProjectList(RootModel[list[ProjectRead]]):
    pass


class TrackerConfigurationError(TrackerError):
    pass


class TrackerCompanyMismatch(TrackerError):
    pass


def decode[Result: BaseModel](
    response: httpx2.Response, schema: type[Result]
) -> Result:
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
        expected_status: int | None = 200,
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
            expected_status=expected_status,
            retry_on_timeout=retry_on_timeout,
            body=body,
            params=params,
            idempotency_key=idempotency_key,
        )

    def _check_company(self, company_id: int) -> None:
        if company_id != self.company_id:
            raise TrackerCompanyMismatch

    def _check_project(self, project: ProjectRead) -> None:
        self._check_company(project.company_id)
        if project.tenant_id != self.tenant_id:
            raise TrackerCompanyMismatch

    def list_projects(self) -> list[ProjectRead]:
        response = self._request(
            "GET", PROJECTS_PATH, scope=PROJECTS_READ_SCOPE, retry_on_timeout=True
        )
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
        project = decode(response, ProjectRead)
        check_resource_id(project.id, project_id)
        self._check_project(project)
        return project

    def create_project(self, body: bytes) -> ProjectRead:
        response = self._request(
            "POST",
            PROJECTS_PATH,
            scope=PROJECTS_WRITE_SCOPE,
            expected_status=201,
            body=body,
        )
        project = decode(response, ProjectRead)
        self._check_project(project)
        return project

    def update_project(self, project_id: UUID, body: bytes) -> ProjectRead:
        response = self._request(
            "PATCH",
            f"{PROJECTS_PATH}/{project_id}",
            scope=PROJECTS_WRITE_SCOPE,
            body=body,
        )
        project = decode(response, ProjectRead)
        check_resource_id(project.id, project_id)
        self._check_project(project)
        return project

    def submit_runs(self, command: RunCommand, key: str) -> RunBatchReceipt:
        response = self._request(
            "POST",
            INTERNAL_RUNS_PATH,
            scope=RUNS_WRITE_SCOPE,
            expected_status=202,
            retry_on_timeout=True,
            body=command.model_dump_json().encode(),
            idempotency_key=key,
        )
        receipt = decode(response, RunBatchReceipt)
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
        return decode(response, schema)

    def list_company_runs(self, params: dict[str, str]) -> CompanyRunHistoryPage:
        result = self._read_run_resource(
            RUNS_PATH, CompanyRunHistoryPage, params=params
        )
        self._check_company(result.company_id)
        return result

    def list_project_runs(
        self, project_id: UUID, params: dict[str, str]
    ) -> RunHistoryPage:
        result = self._read_run_resource(
            f"{PROJECTS_PATH}/{project_id}/runs", RunHistoryPage, params=params
        )
        self._check_company(result.company_id)
        check_resource_id(result.project_id, project_id)
        return result

    def get_run(self, run_id: UUID) -> RunRead:
        result = self._read_run_resource(f"{RUNS_PATH}/{run_id}", RunRead)
        self._check_company(result.config.company_id)
        check_resource_id(result.run_id, run_id)
        return result

    def get_run_summary(self, run_id: UUID) -> RunSummary:
        result = self._read_run_resource(f"{RUNS_PATH}/{run_id}/summary", RunSummary)
        self._check_company(result.company_id)
        check_resource_id(result.run_id, run_id)
        return result

    def get_run_grid(self, run_id: UUID) -> RunGridReport:
        result = self._read_run_resource(f"{RUNS_PATH}/{run_id}/grid", RunGridReport)
        self._check_company(result.company_id)
        check_resource_id(result.run_id, run_id)
        return result

    def get_identity(self) -> Identity:
        response = self._request(
            "GET",
            f"{INTERNAL_API_PREFIX}/whoami",
            scope=WHOAMI_SCOPE,
            expected_status=None,
        )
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
