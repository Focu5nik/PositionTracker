import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { active, ApiError, errorText, readRun, type Company } from "../api";
import { branchesQuery, withTimeout } from "../queryClient";
import { GridMap } from "./GridMap";
import { PhraseTable } from "./PhraseTable";
import { InconsistentReport, metric, type Grid } from "./points";
import { catalogs, statuses } from "./labels";
import { useReportParts, type CheckedRun } from "./queries";

type Back = (active?: boolean) => void;

export function useReport(companyId: number, params: URLSearchParams, back: Back) {
  const client = useQueryClient();
  const [check, setCheck] = useState<{ params: URLSearchParams; allowed?: CheckedRun; error?: unknown }>();
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const runId = params.get("run_id");
    if (runId === null) {
      setCheck(undefined);
      return;
    }
    const controller = new AbortController();
    const signal = withTimeout(controller.signal);
    const key = ["report", companyId, runId.toLowerCase()];
    readRun(companyId, runId, signal).then(run => {
      if (controller.signal.aborted) return;
      if (run.status !== "COMPLETED" && run.status !== "PARTIAL_FAILED") {
        client.removeQueries({ queryKey: key });
        if (active(run.status)) return back(true);
        if (run.status !== "FAILED") throw new Error();
      }
      setCheck({ params, allowed: { run, signal } });
    }).catch(reason => {
      if (controller.signal.aborted) return;
      if (reason instanceof ApiError && [401, 403].includes(reason.status)) client.clear();
      if (reason instanceof ApiError && reason.status === 404) client.removeQueries({ queryKey: key });
      setCheck({ params, error: reason });
    });
    return () => controller.abort();
  }, [companyId, params, back, revision, client]);

  const current = check?.params === params ? check : undefined;
  const run = current?.allowed?.run;
  const parts = useReportParts(companyId, current?.allowed);
  const reason = current?.error ?? parts.error;
  const error = !reason ? undefined
    : reason instanceof ApiError && reason.status === 404 ? "Запуск недоступен"
    : reason instanceof InconsistentReport ? "Данные отчёта не согласованы. Повторите загрузку."
    : errorText(reason, "Не удалось загрузить отчёт.");
  const report = run?.status === "FAILED" ? { run, summary: null, grids: [], skipped: undefined }
    : run && parts.data ? { run, ...parts.data } : undefined;

  function retry() {
    setCheck(undefined);
    setRevision(n => n + 1);
  }
  return { report, error, retry };
}

export function Report({ company, back, report, error, retry }: {
  company: Company; back: Back;
} & ReturnType<typeof useReport>) {
  return (
    <div className="workspace">
      <div className="bar">
        <h1>{company.name}</h1>
        <button className="secondary" onClick={() => back()}>К истории</button>
      </div>
      {error ? <div className="panel bar project">
        <span role="alert">{error}</span>
        <button onClick={retry}>Повторить</button>
      </div> : !report ? <p role="status">Проверяем статус запуска…</p> : <>
        <Summary {...report} />
        {report.grids.length > 0 && <BranchReport companyId={company.id} grids={report.grids} />}
      </>}
    </div>
  );
}

function BranchReport({ companyId, grids }: { companyId: number; grids: Grid[] }) {
  const { data: branches } = useQuery(branchesQuery(companyId));
  const [grid, setGrid] = useState(grids[0]);
  const [keyword, setKeyword] = useState(grid.phrases[0].keyword_id);
  const [selected, select] = useState(grid.center);
  return <>
    <div className="filters map-filters">
      <label>Филиал
        <select value={grid.location_id} onChange={event => {
          const next = grids.find(item => item.location_id === Number(event.target.value))!;
          setGrid(next);
          select(next.center);
        }}>
          {grids.map(item => (
            <option key={item.key} value={item.location_id}>
              {branches?.find(branch => branch.id === item.location_id)?.name || `Филиал №${item.location_id}`}
            </option>
          ))}
        </select>
      </label>
      <label>Поисковая фраза
        <select value={keyword} onChange={event => setKeyword(event.target.value)}>
          {grid.phrases.map(phrase => <option key={phrase.keyword_id} value={phrase.keyword_id}>{phrase.text}</option>)}
        </select>
      </label>
      <p>Сетка {grid.grid_size} × {grid.grid_size} · Радиус {grid.radius_m} м</p>
    </div>
    <GridMap key={grid.key} grid={grid} keyword={keyword} selected={selected} select={select} />
    <PhraseTable grid={grid} keyword={keyword} choose={setKeyword} />
  </>;
}

function Summary({ run, summary, skipped }: NonNullable<ReturnType<typeof useReport>["report"]>) {
  const missing = (skipped ?? run.skipped_location_ids).map(id => {
    const branch = run.config.locations.find(location => location.location_id === id);
    return `Филиал №${id}` + (branch?.external_place_id === null ? " — нет карточки в каталоге" : "");
  });
  return (
    <div className="panel report">
      <div className="bar">
        <h2>{catalogs[run.catalog_code]} · {new Date(run.accepted_at).toLocaleString("ru-RU")}</h2>
        <span className={`status ${run.status}`}>{statuses[run.status]}</span>
      </div>
      <p>ID запуска — <code>{run.run_id}</code></p>
      {!summary ? <>
        <h3>Замер завершился ошибкой</h3>
        <p>Проверок — {run.check_count}. С ошибкой — {run.failed_check_count}. Успешных — {run.succeeded_check_count}.</p>
      </> : <>
        {run.status === "PARTIAL_FAILED" &&
          <p className="warning" role="status">Часть проверок завершилась с ошибкой. Показаны доступные результаты.</p>}
        {summary.total_checks === 0 && <p className="warning">Для этого запуска нет точек проверки.</p>}
        <h3>Итоги запуска</h3>
        <dl className="metrics">
          <div><dt>Пригодные измерения</dt><dd>{summary.valid_checks} / {summary.total_checks}</dd></div>
          <div><dt>Покрытие</dt><dd>{metric(summary.coverage_pct, true)}</dd></div>
          <div><dt>Средняя позиция</dt><dd>{metric(summary.avg_found_rank)}</dd></div>
          <div><dt>Топ-3</dt><dd>{metric(summary.top3_pct, true)}</dd></div>
          <div><dt>Топ-10</dt><dd>{metric(summary.top10_pct, true)}</dd></div>
        </dl>
        <p>Ошибок — {summary.failed_checks}. Исключено измерений — {summary.data_quality_excluded}.</p>
      </>}
      {missing.length > 0 && <>
        <h3>Пропущенные филиалы</h3>
        <ul>{missing.map(text => <li key={text}>{text}</li>)}</ul>
      </>}
    </div>
  );
}
