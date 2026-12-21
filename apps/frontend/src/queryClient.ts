import { QueryCache, QueryClient, queryOptions } from "@tanstack/react-query";
import { ApiError, readBranches, readProject, type ProjectCatalog } from "./api";

export function createCompanyClient(onDenied: (error: ApiError) => void) {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: false,
        refetchOnWindowFocus: false,
        refetchOnReconnect: false,
        gcTime: 300_000,
      },
    },
    queryCache: new QueryCache({
      onError(error, query) {
        if (!(error instanceof ApiError)) return;
        const [resource] = query.queryKey;
        const missingCompany = error.status === 404 && (resource === "project" || resource === "runs");
        if (error.status === 401 || error.status === 403 || missingCompany) onDenied(error);
      },
    }),
  });
}

export function withTimeout(signal: AbortSignal) {
  return AbortSignal.any([signal, AbortSignal.timeout(20_000)]);
}

export function projectQuery(companyId: number, catalog: ProjectCatalog) {
  return queryOptions({
    queryKey: ["project", companyId, catalog],
    queryFn: ({ signal }) => readProject(companyId, catalog, withTimeout(signal)),
    staleTime: 30_000,
  });
}

export function branchesQuery(companyId: number) {
  return queryOptions({
    queryKey: ["branches", companyId],
    queryFn: ({ signal }) => readBranches(companyId, withTimeout(signal)),
    staleTime: 60_000,
  });
}
