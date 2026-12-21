import { buildGrids, InconsistentReport, type GridReport } from "./runs/points";

export type Company = { id: number; name: string; is_owner: boolean };

const api = "/api/v1/";

export async function ownedCompanies(): Promise<Company[] | null> {
  const response = await fetch(api + "companies", { cache: "no-store" });
  if (response.status === 403) return null;
  if (!response.ok) throw new Error();
  const companies: Company[] = await response.json();
  return companies.filter(company => company.is_owner === true);
}

async function csrfToken(response: Response): Promise<string> {
  if (!response.ok) throw new Error();
  const { csrfToken } = await response.json();
  if (typeof csrfToken !== "string" || !csrfToken) throw new Error();
  return csrfToken;
}

async function getToken(signal?: AbortSignal) {
  return csrfToken(await fetch(api + "auth/csrf", { cache: "no-store", signal }));
}

export async function signIn(fields: FormData) {
  const token = await getToken();
  const response = await fetch(api + "auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": token },
    body: JSON.stringify(Object.fromEntries(fields)),
  });
  if (response.status === 403 && response.headers.get("content-type")?.includes("application/json")) {
    return null;
  }
  return csrfToken(response);
}

export async function signOut(token?: string) {
  const response = await fetch(api + "auth/logout", {
    method: "POST",
    headers: { "X-CSRFToken": token ?? await getToken() },
  });
  if (response.status !== 204) throw new Error();
}

export type Settings = { keywords: string[]; grid: { size: number; radius_m: number } };
export type ProjectCatalog = "fake_maps" | "yandex_maps";
export type Project = Settings & { id: string; catalog_code: ProjectCatalog; config_version: number };
export type Branch = {
  id: number;
  name: string;
  address: string;
  catalogs: Run["catalog_code"][];
  is_active: boolean;
  fake_external_place_id: string | null;
};
export type Run = {
  run_id: string;
  accepted_at: string;
  catalog_code: "fake_maps" | "yandex_maps" | "2gis_maps";
  status: "PENDING" | "RUNNING" | "COMPLETED" | "PARTIAL_FAILED" | "FAILED";
  settings?: Settings | null;
};
export type Attempt = { key: string; body: { catalogs: [ProjectCatalog]; location_ids?: number[] } };

export class ApiError extends Error {
  constructor(readonly status: number, detail?: string) {
    super(status === 403
      ? detail === "Tracker is disabled."
        ? "Мониторинг отключён для этой компании."
        : "Сессия истекла. Обновите страницу и войдите снова."
      : status === 404 ? "Данные недоступны. Обновите страницу." : "");
  }
}

export function errorText(error: unknown, fallback: string) {
  return error instanceof ApiError && error.message ? error.message : fallback;
}

async function request<T>(companyId: number, path: string, signal: AbortSignal,
  write?: { method: "POST" | "PATCH"; body: object; token?: string; key?: string },
): Promise<T> {
  const headers = new Headers();
  if (write) {
    headers.set("Content-Type", "application/json");
    headers.set("X-CSRFToken", write.token ?? await getToken(signal));
    if (write.key) headers.set("Idempotency-Key", write.key);
  }
  const response = await fetch(`${api}companies/${companyId}/${path}`, {
    cache: "no-store", signal, headers, method: write?.method, body: JSON.stringify(write?.body),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new ApiError(response.status, data?.detail);
  }
  if (write?.key && response.status !== 202) throw new Error();
  return response.json();
}

export async function readProject(id: number, catalog: ProjectCatalog, signal: AbortSignal) {
  const projects = await request<Project[]>(id, "tracking-projects", signal);
  return projects.find(project => project.catalog_code === catalog) ?? null;
}

export function sameKeywords(left: string[], right: string[]) {
  return left.length === right.length && left.every(keyword => right.includes(keyword));
}

export function saveProject(id: number, catalog: ProjectCatalog, project: Project | null, settings: Settings,
  signal: AbortSignal, token?: string,
) {
  if (!project) {
    return request<Project>(id, "tracking-projects", signal, {
      method: "POST", token, body: { catalog_code: catalog, ...settings },
    });
  }
  const { keywords, grid } = settings;
  const changes: Partial<Settings> = {};
  if (!sameKeywords(project.keywords, keywords)) changes.keywords = keywords;
  if (grid.size !== project.grid.size || grid.radius_m !== project.grid.radius_m) changes.grid = grid;
  if (!changes.keywords && !changes.grid) return Promise.resolve(project);
  return request<Project>(id, `tracking-projects/${project.id}`, signal, {
    method: "PATCH", token, body: { config_version: project.config_version, ...changes },
  });
}

export async function readBranches(id: number, signal: AbortSignal) {
  const branches = await request<Branch[]>(id, "locations", signal);
  return branches.filter(branch => branch.is_active);
}

export type RunPage = { company_id: number; items: Run[]; next_cursor: string | null };

export async function readRuns(id: number, query: string, signal: AbortSignal) {
  const page = await request<RunPage>(id, "tracking-runs" + (query ? "?" + query : ""), signal);
  if (page.company_id !== id) throw new Error();
  return page;
}

export type RunDetails = Run & {
  config: {
    company_id: number;
    grid: Settings["grid"];
    keywords: { keyword_id: string; text: string }[];
    locations: { location_id: number; external_place_id: string | null }[];
  };
  check_count: number;
  failed_check_count: number;
  succeeded_check_count: number;
  skipped_location_ids: number[];
};
type ReportHeader = {
  run_id: string; company_id: number; catalog_code: Run["catalog_code"]; report_status: Run["status"];
};
type RunSummary = ReportHeader & {
  total_checks: number;
  valid_checks: number;
  failed_checks: number;
  data_quality_excluded: number;
  avg_found_rank: number | null;
  coverage_pct: number | null;
  top3_pct: number | null;
  top10_pct: number | null;
};

export function active(status: Run["status"]) {
  return status === "PENDING" || status === "RUNNING";
}

export async function readRun(id: number, runId: string, signal: AbortSignal) {
  if (!/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(runId)) throw new ApiError(404);
  runId = runId.toLowerCase();
  const path = "tracking-runs/" + encodeURIComponent(runId);
  const run = await request<RunDetails>(id, path, signal);
  if (run.run_id !== runId || run.config.company_id !== id) throw new ApiError(404);
  return run;
}

export async function readReportParts(run: RunDetails, signal: AbortSignal) {
  const { run_id: runId, config: { company_id: id } } = run;
  const path = "tracking-runs/" + encodeURIComponent(runId);
  const controller = new AbortController();
  const shared = AbortSignal.any([signal, controller.signal]);
  const [summary, grid] = await Promise.all([
    request<RunSummary>(id, path + "/summary", shared),
    request<ReportHeader & GridReport>(id, path + "/grid", shared),
  ]).catch(error => {
    controller.abort();
    throw error;
  });
  if ([summary, grid].some(part => part.run_id !== runId || part.company_id !== id
      || part.report_status !== run.status || part.catalog_code !== run.catalog_code)) {
    throw new InconsistentReport();
  }
  return { summary, grids: buildGrids(grid), skipped: grid.skipped_location_ids };
}

export async function submitRun(id: number, attempt: Attempt, signal: AbortSignal, token?: string) {
  const receipt = await request<{ runs: Pick<Run, "run_id" | "catalog_code">[] }>(
    id, "tracking-runs", signal, { method: "POST", token, ...attempt },
  );
  const run = receipt.runs.find(item => item.catalog_code === attempt.body.catalogs[0]);
  if (!run?.run_id) throw new Error();
  return run.run_id;
}
