import { useEffect, useState } from "react";
import { ApiError, errorText, type Branch, type Project, type RunPage } from "./api";

type Snapshot<T> = { value?: T };

export class CompanyCache {
  project: Snapshot<Project | null> = {};
  branches: Snapshot<Branch[]> = {};
  history = new Map<string, RunPage>();

  clear() {
    this.project.value = undefined;
    this.branches.value = undefined;
    this.history.clear();
  }
}

export function useCompanyRead<T>(companyId: number, read: (id: number, signal: AbortSignal) => Promise<T>,
  failure: string, snapshot: Snapshot<T>,
) {
  const [data, setValue] = useState<T | undefined>(() => snapshot.value);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);

  function setData(value: T | undefined) {
    snapshot.value = value;
    setValue(value);
  }

  useEffect(() => {
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(20000)]);
    read(companyId, signal).then(value => {
      if (!controller.signal.aborted) setData(value);
    }).catch(reason => {
      if (controller.signal.aborted) return;
      if (reason instanceof ApiError && reason.status < 500) setData(undefined);
      setError(errorText(reason, failure));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [companyId, read, failure, revision, snapshot]);

  function refresh() {
    setLoading(true);
    setError("");
    setRevision(n => n + 1);
  }

  return { data, setData, error, refresh, loading };
}
