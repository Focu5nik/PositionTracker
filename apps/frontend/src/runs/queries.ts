import { useEffect } from "react";
import { skipToken, useInfiniteQuery, useQuery, useQueryClient, type InfiniteData, type QueryClient } from "@tanstack/react-query";
import { readReportParts, readRuns, type RunDetails, type RunPage } from "../api";
import { withTimeout } from "../queryClient";

export type CheckedRun = { run: RunDetails; signal: AbortSignal };

export function useReportParts(companyId: number, checked?: CheckedRun) {
  const run = checked?.run;
  const ready = checked && (run?.status === "COMPLETED" || run?.status === "PARTIAL_FAILED");
  return useQuery({
    queryKey: ["report", companyId, run?.run_id, run?.catalog_code, run?.status],
    queryFn: ready
      ? ({ signal }) => readReportParts(checked.run, AbortSignal.any([signal, checked.signal]))
      : skipToken,
    staleTime: Infinity,
    gcTime: 30 * 60_000,
  });
}

const maxSelections = 6;
const historyKey = (companyId: number, query?: string) =>
  query === undefined ? ["runs", companyId] : ["runs", companyId, query];

function firstPageOnly(client: QueryClient, companyId: number, query?: string) {
  const filters = { queryKey: historyKey(companyId, query) };
  for (const [key, data] of client.getQueriesData<InfiniteData<RunPage>>(filters)) {
    if (!data || data.pages.length <= 1) continue;
    client.setQueryData(key, {
      pages: data.pages.slice(0, 1), pageParams: data.pageParams.slice(0, 1),
    }, { updatedAt: client.getQueryState(key)?.dataUpdatedAt });
  }
}

export function refreshHistory(client: QueryClient, companyId: number, query?: string) {
  const filters = { queryKey: historyKey(companyId, query) };
  void client.cancelQueries(filters);
  firstPageOnly(client, companyId, query);
  return client.invalidateQueries(filters);
}

export function useHistory(companyId: number, query: string) {
  const client = useQueryClient();
  const result = useInfiniteQuery({
    queryKey: historyKey(companyId, query),
    staleTime: 10_000,
    initialPageParam: "",
    queryFn: ({ pageParam, signal }) => {
      const params = new URLSearchParams(query);
      if (pageParam) params.set("cursor", pageParam);
      return readRuns(companyId, params.toString(), withTimeout(signal));
    },
    getNextPageParam: page => page.next_cursor,
  });

  useEffect(() => {
    const inactive = client.getQueryCache().findAll({ queryKey: historyKey(companyId), type: "inactive" });
    inactive.sort((a, b) => b.state.dataUpdatedAt - a.state.dataUpdatedAt);
    for (const entry of inactive.slice(maxSelections - 1)) {
      client.removeQueries({ queryKey: entry.queryKey, exact: true });
    }
    return () => firstPageOnly(client, companyId, query);
  }, [client, companyId, query]);

  return result;
}
