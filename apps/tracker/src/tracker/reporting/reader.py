from typing import Protocol
from uuid import UUID

from apps.tracker_contract.reporting import RunGridReport, RunSummary


class ReportReader(Protocol):
    async def get_run_summary(
        self, tenant_id: int, company_id: int, run_id: UUID
    ) -> RunSummary | None: ...

    async def get_grid(
        self, tenant_id: int, company_id: int, run_id: UUID
    ) -> RunGridReport | None: ...
