import { useCallback, useEffect, useState } from "react";
import { QueryClientProvider, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorText, type ApiError, type Company, type ProjectCatalog } from "./api";
import { createCompanyClient, projectQuery } from "./queryClient";
import { ProjectForm } from "./projects/ProjectForm";
import { History } from "./runs/History";
import { NewRun } from "./runs/NewRun";
import { Report, useReport } from "./runs/Report";
import { refreshHistory } from "./runs/queries";

type Props = { company: Company; token?: string };

export function Dashboard(props: Props) {
  const [denied, setDenied] = useState<ApiError>();
  const [client] = useState(() => createCompanyClient(setDenied));
  if (denied) return <div className="workspace">
    <div className="panel bar project">
      <p role="alert">{errorText(denied, "Данные недоступны.")}</p>
      <button onClick={() => location.reload()}>Повторить</button>
    </div>
  </div>;
  return <QueryClientProvider client={client}><CompanyScreen {...props} /></QueryClientProvider>;
}

function CompanyScreen({ company, token }: Props) {
  const client = useQueryClient();
  useEffect(() => () => client.clear(), [client]);
  const [params, setParams] = useState(() => new URLSearchParams(location.search));
  const [pending, setPending] = useState(false);
  const [opening, setOpening] = useState(false);

  const navigate = useCallback((next: URLSearchParams, active = false) => {
    next.set("company_id", String(company.id));
    const url = "/monitoring/?" + next;
    if (active) history.replaceState(null, "", url);
    else history.pushState(null, "", url);
    setOpening(next.has("run_id"));
    if (!next.has("run_id")) setPending(active);
    setParams(next);
  }, [company.id]);

  useEffect(() => {
    const initial = new URLSearchParams(location.search);
    if (!initial.has("company_id")) {
      initial.set("company_id", String(company.id));
      history.replaceState(null, "", "?" + initial);
    }
    function restore() {
      setOpening(false);
      setPending(false);
      setParams(new URLSearchParams(location.search));
    }
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, [company.id]);

  const back = useCallback((active = false) => {
    if (active) void refreshHistory(client, company.id);
    const next = new URLSearchParams(params);
    next.delete("run_id");
    navigate(next, active);
  }, [params, navigate, client, company.id]);

  const runId = params.get("run_id");
  const result = useReport(company.id, params, back);
  if (runId !== null && (!opening || result.error || result.report)) {
    return <Report key={runId} company={company} back={back} {...result}
      retry={() => { setOpening(false); result.retry(); }} />;
  }
  return <Workspace company={company} token={token} params={params} pending={pending} navigate={navigate} />;
}

function Workspace({ company, token, params, pending, navigate }: Props & {
  params: URLSearchParams; pending: boolean; navigate: (next: URLSearchParams) => void;
}) {
  const client = useQueryClient();
  const catalog: ProjectCatalog = params.get("project_catalog") === "yandex_maps" ? "yandex_maps" : "fake_maps";
  const options = projectQuery(company.id, catalog);
  const { data: project, error, refetch, fetchStatus } = useQuery(options);
  const loading = fetchStatus !== "idle";
  const opening = params.has("run_id");
  const [dialog, setDialog] = useState<"project" | "run" | null>(null);
  const [receipt, setReceipt] = useState("");
  const [notice, setNotice] = useState("");
  const close = () => setDialog(null);

  return (
    <div className="workspace">
      <div className="bar">
        <h1>{company.name}</h1>
        {project && !error && <button disabled={opening || loading} onClick={() => {
          void refetch();
          setDialog("run");
        }}>Новый запуск</button>}
      </div>
      <div className="panel bar project">
        {error ? <>
          <p role="alert">{errorText(error, "Не удалось загрузить проект.")}</p>
          <button className="secondary" disabled={loading} onClick={() => { close(); void refetch(); }}>Повторить</button>
        </> : project === undefined ? <p role="status">Загружаем проект…</p> : <>
          <div>
            <label className="project-catalog">Источник проекта
              <select value={catalog} disabled={opening || !!dialog} onChange={event => {
                const next = new URLSearchParams(params);
                next.set("project_catalog", event.target.value);
                setNotice("");
                navigate(next);
              }}>
                <option value="fake_maps">Fake Maps</option>
                <option value="yandex_maps">Яндекс Карты</option>
              </select>
            </label>
            <p>{project
              ? `Фраз в проекте — ${project.keywords.length} · Сетка ${project.grid.size} × ${project.grid.size} · Радиус ${project.grid.radius_m} м`
              : "Создайте проект, чтобы проверить позиции филиалов."}</p>
          </div>
          <button disabled={opening || loading} className={project ? "secondary" : ""} onClick={() => setDialog("project")}>
            {project ? "Настройки проекта" : "Создать проект"}
          </button>
        </>}
      </div>
      {notice && <p className="notice" role="status">{notice}</p>}
      {pending && <p role="status" className="notice">Замер ещё выполняется</p>}
      <History companyId={company.id} receipt={receipt} params={params} navigate={navigate} />
      {dialog === "project" && project !== undefined &&
        <ProjectForm key={catalog} catalog={catalog} companyId={company.id} token={token} project={project} close={close}
          saved={value => {
            client.setQueryData(options.queryKey, value);
            setNotice("Настройки проекта сохранены.");
            close();
          }} />}
      {dialog === "run" && project && !error &&
        <NewRun key={catalog} companyId={company.id} token={token} project={project} close={close} checkingProject={loading}
          accepted={id => {
            void refreshHistory(client, company.id);
            setReceipt(id);
            setNotice("Запуск принят.");
            close();
          }} />}
    </div>
  );
}
