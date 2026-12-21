import { useQueryClient } from "@tanstack/react-query";
import { active, ApiError, errorText } from "../api";
import { catalogs, statuses } from "./labels";
import { refreshHistory, useHistory } from "./queries";
import { RunSettings } from "./RunSettings";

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
  params: URLSearchParams;
  receipt: string;
  navigate: (next: URLSearchParams) => void;
};

export function History({ companyId, params, navigate, receipt }: Props) {
  const client = useQueryClient();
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
  const filters = query.toString();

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
          <button className="secondary" onClick={() => {
            const next = new URLSearchParams();
            const source = params.get("project_catalog");
            if (source) next.set("project_catalog", source);
            navigate(next);
          }}>Сбросить фильтры</button>}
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
        <button className="secondary" disabled={invalid}
          onClick={() => void refreshHistory(client, companyId, filters)}>Обновить</button>
      </div>
      {invalid ? <p role="alert">Проверьте даты. Начало периода должно быть не позднее конца.</p>
        : <Pages companyId={companyId} query={filters} receipt={receipt}
            opening={params.get("run_id")} open={id => change("run_id", id)} />}
    </div>
  );
}

function Pages({ companyId, query, receipt, open, opening }: {
  companyId: number; query: string; receipt: string;
  open: (id: string) => void; opening: string | null;
}) {
  const history = useHistory(companyId, query);
  const { data, error, isFetching: loading, isFetchingNextPage, fetchNextPage, hasNextPage } = history;
  const invalid = error instanceof ApiError && error.status === 422;
  const items = invalid && !history.isFetchNextPageError ? undefined : data?.pages.flatMap(page => page.items);
  const retry = history.isFetchNextPageError ? fetchNextPage : history.refetch;
  return <>
    {loading && items && !isFetchingNextPage && <span className="refreshing" role="status">Обновляем историю…</span>}
    {receipt && query && items && !loading && !error && !items.some(run => run.run_id === receipt) &&
      <p className="hint">Новый запуск не виден в списке. Попробуйте сбросить фильтры.</p>}
    {items && (items.length === 0
      ? <p>{query ? "Нет запусков с такими фильтрами." : "Пока нет запусков."}</p>
      : <>
        <div className="columns" aria-hidden="true">
          <span>Дата и время</span><span>Каталог</span><span>Статус</span><span>Настройки</span><span />
        </div>
        <ul aria-busy={loading}>{items.map(run => (
          <li key={run.run_id}>
            <time dateTime={run.accepted_at}>{new Date(run.accepted_at).toLocaleString("ru-RU")}</time>
            <span className="catalog">{catalogs[run.catalog_code]}</span>
            <span className={`status ${run.status}`}>{statuses[run.status]}</span>
            <div className="history-settings"><RunSettings settings={run.settings} /></div>
            {!active(run.status) && <button className="secondary" disabled={opening === run.run_id}
              onClick={() => open(run.run_id)}>{opening === run.run_id ? "Открываем…" : "Открыть"}</button>}
          </li>
        ))}</ul>
      </>)}
    {loading && !items && <p role="status">Загружаем историю…</p>}
    {error ? <div className="bar"><span role="alert">
      {invalid ? "Проверьте параметры истории." : errorText(error, "Не удалось загрузить историю.")}
    </span>
      <button disabled={loading} onClick={() => void retry()}>Повторить</button>
    </div> : hasNextPage && items && (!loading || isFetchingNextPage) &&
      <div className="bar page-actions">
        <span>Показано запусков — {items.length}</span>
        <button className="secondary" disabled={loading} onClick={() => void fetchNextPage()}>
          {loading ? "Загружаем ещё…" : "Ещё"}
        </button>
      </div>}
  </>;
}
