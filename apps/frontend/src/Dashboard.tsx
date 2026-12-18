import { useCallback, useEffect, useState } from "react";
import { readProject, type Company } from "./api";
import { ProjectForm } from "./projects/ProjectForm";
import { History } from "./runs/History";
import { NewRun } from "./runs/NewRun";
import { Report, useReport } from "./runs/Report";
import { CompanyCache, useCompanyRead } from "./useCompanyRead";

type Props = { company: Company; token?: string };

export function Dashboard({ company, token }: Props) {
  const [cache] = useState(() => new CompanyCache());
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
    const next = new URLSearchParams(params);
    next.delete("run_id");
    navigate(next, active);
  }, [params, navigate]);

  const runId = params.get("run_id");
  const result = useReport(company.id, runId, back, cache);
  if (runId !== null && (!opening || result.error || result.report)) {
    return <Report key={runId} company={company} back={back} cache={cache} {...result}
      retry={() => { setOpening(false); result.retry(); }} />;
  }
  return <Workspace company={company} token={token} params={params} pending={pending} navigate={navigate} cache={cache} />;
}

function Workspace({ company, token, params, pending, navigate, cache }: Props & {
  params: URLSearchParams; pending: boolean; navigate: (next: URLSearchParams) => void; cache: CompanyCache;
}) {
  const { data: project, setData, error, refresh, loading } =
    useCompanyRead(company.id, readProject, "Не удалось загрузить проект.", cache.project);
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
          refresh();
          setDialog("run");
        }}>Новый запуск</button>}
      </div>
      <div className="panel bar project">
        {error ? <>
          <p role="alert">{error}</p>
          <button className="secondary" onClick={() => { close(); refresh(); }}>Повторить</button>
        </> : project === undefined ? <p role="status">Загружаем проект…</p> : <>
          <div>
            <strong>Fake Maps</strong>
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
      <History key={String(pending)} companyId={company.id} receipt={receipt} params={params}
        navigate={navigate} cache={cache.history} />
      {dialog === "project" && project !== undefined &&
        <ProjectForm companyId={company.id} token={token} project={project} close={close}
          saved={value => {
            setData(value);
            setNotice("Настройки проекта сохранены.");
            close();
          }} />}
      {dialog === "run" && project && !error &&
        <NewRun companyId={company.id} token={token} project={project} close={close} checkingProject={loading} cache={cache}
          accepted={id => {
            setReceipt(id);
            setNotice(`Запуск принят. ID запуска — ${id}`);
            close();
          }} />}
    </div>
  );
}
