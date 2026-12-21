import { useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ApiError, errorText, submitRun, type Attempt, type Branch, type Project } from "../api";
import { branchLabel, catalogs } from "./labels";
import { Dialog } from "../Dialog";
import { branchesQuery } from "../queryClient";

type Props = {
  companyId: number;
  project: Project;
  checkingProject: boolean;
  token?: string;
  close: () => void;
  accepted: (id: string) => void;
};

export function NewRun({ companyId, project, token, close, accepted, checkingProject }: Props) {
  const { data: branches, error, refetch, fetchStatus } =
    useQuery({ ...branchesQuery(companyId), refetchOnMount: "always" });
  const loading = fetchStatus !== "idle";
  const checking = checkingProject || loading;
  const catalog = project.catalog_code;
  const external = catalog === "yandex_maps";
  const hasCard = (branch: Branch) => branch.catalogs?.includes(catalog)
    ?? (!external && !!branch.fake_external_place_id);
  const [selected, setSelected] = useState<number[] | undefined>(external ? [] : undefined);
  const [retry, setRetry] = useState<Attempt>();
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState("");
  const ids = selected ?? branches?.map(branch => branch.id) ?? [];
  const all = ids.length === branches?.length;
  const skipped = branches?.filter(branch => ids.includes(branch.id) && !hasCard(branch)).length ?? 0;
  const { grid, keywords } = project;
  const estimate = (ids.length - skipped) * grid.size ** 2 * keywords.length;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!estimate || busy || checking) return;
    const attempt: Attempt = retry ?? {
      key: crypto.randomUUID(),
      body: { catalogs: [catalog], ...((external || !all) && { location_ids: ids }) },
    };
    setBusy(true);
    setFailure("");
    try {
      accepted(await submitRun(companyId, attempt, AbortSignal.timeout(20000), token));
    } catch (reason) {
      if (reason instanceof ApiError && reason.status < 500) {
        setFailure(errorText(reason, reason.status === 422
          ? "Проверьте данные филиалов. Закройте окно и откройте его снова, чтобы обновить список."
          : "Запрос отклонён. Проверьте историю запусков."));
      } else {
        setRetry(attempt);
        setFailure("Подтверждение не получено. Повторите отправку в этом окне с тем же ключом или проверьте историю перед новым запуском.");
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title="Новый запуск" busy={busy} close={close}>
      <p>{catalogs[catalog]} · Версия {project.config_version}</p>
      <div className="settings">
        <strong>Сетка {grid.size} × {grid.size} · Радиус {grid.radius_m} м</strong>
        <p>{keywords.map(text => `«${text}»`).join(", ")}</p>
      </div>
      {error ? <>
        <p role="alert">{errorText(error, "Не удалось загрузить филиалы.")}</p>
        <button disabled={loading} onClick={() => void refetch()}>Повторить</button>
      </> : !branches || (loading && !branches.length) ? <p role="status">Загружаем филиалы…</p>
        : !branches.length ? <p>Нет активных филиалов.</p> : (
          <form onSubmit={submit}>
            <fieldset disabled={busy || loading || !!retry}>
              <legend>Филиалы</legend>
              <label>
                <input type="checkbox" checked={all} onChange={() => setSelected(all ? [] : undefined)} />
                Все активные филиалы
              </label>
              {branches.map(branch => (
                <label key={branch.id}>
                  <input type="checkbox" checked={ids.includes(branch.id)}
                    onChange={event => setSelected(event.target.checked
                      ? [...ids, branch.id] : ids.filter(id => id !== branch.id))} />
                  {branchLabel(branch.id, branch)}{!hasCard(branch) && " · Нет карточки"}
                </label>
              ))}
            </fieldset>
            <p className="estimate">Ожидается проверок <strong>{estimate}</strong></p>
            {skipped > 0 && <p>Будут пропущены филиалы без карточки {catalogs[catalog]} ({skipped}).</p>}
            {failure && <p role="alert">{failure}</p>}
            <div className="actions">
              <button type="button" className="secondary" disabled={busy} onClick={close}>
                {retry ? "К истории" : "Отмена"}
              </button>
              <button disabled={busy || checking || !estimate}>
                {checking ? "Проверяем данные…" : busy ? "Отправляем…" : retry ? "Повторить отправку" : "Запустить замер"}
              </button>
            </div>
          </form>
        )}
    </Dialog>
  );
}
