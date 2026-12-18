import { useEffect, useState } from "react";
import { active, ApiError, errorText, readRuns, type RunPage } from "../api";
import { catalogs, statuses } from "./labels";

function boundary(value: string, nextDay: boolean) {
  const date = new Date(value + "T00:00:00");
  const pad = (n: number) => String(n).padStart(2, "0");
  const day = () => `${String(date.getFullYear()).padStart(4, "0")}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  if (day() !== value) return null;
  if (nextDay) date.setDate(date.getDate() + 1);
  const offset = -date.getTimezoneOffset();
  const zone = pad(Math.floor(Math.abs(offset) / 60)) + ":" + pad(Math.abs(offset) % 60);
  return `${day()}T${pad(date.getHours())}:${pad(date.getMinutes())}:00${offset >= 0 ? "+" : "-"}${zone}`;
}

type Props = {
  companyId: number;
  cache: Map<string, RunPage>;
  params: URLSearchParams;
  receipt: string;
  navigate: (next: URLSearchParams) => void;
};

export function History({ companyId, params, navigate, receipt, cache }: Props) {
  const [revision, setRevision] = useState(0);
  const catalog = params.get("catalog_code") ?? "";
  const status = params.get("status") ?? "";
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const start = from && boundary(from, false);
  const end = to && boundary(to, true);
  const invalid = start === null || end === null || (!!from && !!to && from > to);
  const query = new URLSearchParams();
  if (catalog) query.set("catalog_code", catalog);
  if (status) query.set("status", status);
  if (start) query.set("accepted_from", start);
  if (end) query.set("accepted_before", end);

  function change(name: string, value: string) {
    const next = new URLSearchParams(params);
    next.delete("run_id");
    if (value) next.set(name, value);
    else next.delete(name);
    navigate(next);
  }

  return (
    <div className="panel history">
      <div className="bar">
        <h2>История запусков</h2>
        {(query.size > 0 || invalid) &&
          <button className="secondary" onClick={() => navigate(new URLSearchParams())}>Сбросить фильтры</button>}
      </div>
      <div className="filters">
        <label>Каталог
          <select value={catalog} onChange={event => change("catalog_code", event.target.value)}>
            <option value="">Все каталоги</option>
            {Object.entries(catalogs).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label>Статус
          <select value={status} onChange={event => change("status", event.target.value)}>
            <option value="">Все статусы</option>
            {Object.entries(statuses).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label>Дата с<input type="date" value={from} onChange={event => change("from", event.target.value)} /></label>
        <label>Дата по<input type="date" value={to} onChange={event => change("to", event.target.value)} /></label>
        <button className="secondary" disabled={invalid} onClick={() => setRevision(n => n + 1)}>Обновить</button>
      </div>
      {invalid ? <p role="alert">Проверьте даты. Начало периода должно быть не позднее конца.</p>
        : <Pages key={`${query}:${receipt}:${revision}`} companyId={companyId} query={query.toString()}
            receipt={receipt} cache={cache} opening={params.get("run_id")} open={id => change("run_id", id)} />}
    </div>
  );
}

function Pages({ companyId, query, receipt, open, cache, opening }: {
  companyId: number; query: string; receipt: string; open: (id: string) => void;
  cache: Map<string, RunPage>; opening: string | null;
}) {
  const [page, setPage] = useState(() => cache.get(query));
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [request, setRequest] = useState({ cursor: "" });

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams(query);
    if (request.cursor) params.set("cursor", request.cursor);
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(20000)]);
    readRuns(companyId, params.toString(), signal).then(next => {
      if (controller.signal.aborted) return;
      if (request.cursor) {
        setPage(prev => prev && { ...next, items: [...prev.items, ...next.items] });
      } else {
        cache.delete(query);
        if (cache.size >= 6) cache.delete(cache.keys().next().value!);
        cache.set(query, next);
        setPage(next);
      }
    }).catch(reason => {
      if (controller.signal.aborted) return;
      if (reason instanceof ApiError && [401, 403, 404].includes(reason.status)) {
        cache.clear();
        setPage(undefined);
      } else if (reason instanceof ApiError && reason.status === 422 && !request.cursor) {
        cache.delete(query);
        setPage(undefined);
      }
      setError(reason instanceof ApiError && reason.status === 422
        ? "Проверьте параметры истории." : errorText(reason, "Не удалось загрузить историю."));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [companyId, query, request, cache]);

  function load(cursor: string) {
    setError("");
    setLoading(true);
    setRequest({ cursor });
  }

  const next = page?.next_cursor;
  return <>
    {loading && page && !request.cursor && <span className="refreshing" role="status">Обновляем историю…</span>}
    {receipt && query && page && !loading && !error && !page.items.some(run => run.run_id === receipt) &&
      <p className="hint">Новый запуск не виден в списке. Попробуйте сбросить фильтры.</p>}
    {page && (page.items.length === 0
      ? <p>{query ? "Нет запусков с такими фильтрами." : "Пока нет запусков."}</p>
      : <>
        <div className="columns" aria-hidden="true">
          <span>Дата и время</span><span>Каталог</span><span>Статус</span><span>ID запуска</span><span />
        </div>
        <ul aria-busy={loading}>{page.items.map(run => (
          <li key={run.run_id}>
            <time dateTime={run.accepted_at}>{new Date(run.accepted_at).toLocaleString("ru-RU")}</time>
            <span className="catalog">{catalogs[run.catalog_code]}</span>
            <span className={`status ${run.status}`}>{statuses[run.status]}</span>
            <code>{run.run_id}</code>
            {!active(run.status) && <button className="secondary" disabled={opening === run.run_id}
              onClick={() => open(run.run_id)}>{opening === run.run_id ? "Открываем…" : "Открыть"}</button>}
          </li>
        ))}</ul>
      </>)}
    {loading && !page && <p role="status">Загружаем историю…</p>}
    {error ? <div className="bar"><span role="alert">{error}</span>
      <button onClick={() => load(page ? request.cursor : "")}>Повторить</button>
    </div> : next && (!loading || request.cursor) &&
      <div className="bar page-actions">
        <span>Показано запусков — {page.items.length}</span>
        <button className="secondary" disabled={loading} onClick={() => load(next)}>
          {loading ? "Загружаем ещё…" : "Ещё"}
        </button>
      </div>}
  </>;
}
