import { useState, type FormEvent } from "react";
import { ApiError, errorText, readProject, sameKeywords, saveProject, type Project, type ProjectCatalog } from "../api";
import { catalogs } from "../runs/labels";
import { Dialog } from "../Dialog";

type Props = {
  companyId: number;
  catalog: ProjectCatalog;
  project: Project | null;
  token?: string;
  close: () => void;
  saved: (value: Project) => void;
};

function validate(keywords: string[]) {
  if (keywords.length > 50) return "Допустимо не более 50 фраз.";
  if (keywords.some(text => !text)) return "Введите фразу в каждой строке.";
  if (keywords.some(text => Array.from(text).length > 200)) return "В одной фразе допустимо до 200 символов.";
  if (new Set(keywords).size !== keywords.length) return "Фразы не должны повторяться.";
}

export function ProjectForm({ companyId, catalog, project, token, close, saved }: Props) {
  const [base, setBase] = useState(project);
  const [text, setText] = useState(project?.keywords.join("\n") ?? "");
  const [grid, setGrid] = useState(project?.grid ?? { size: 5, radius_m: 2000 });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState(false);
  const keywords = text.split("\n").map(line => line.trim().replace(/\s+/gu, " "));

  async function loadCurrent() {
    setBusy(true);
    try {
      const current = await readProject(companyId, catalog, AbortSignal.timeout(20000));
      if (!current) throw new Error();
      setBase(current);
      setGrid(current.grid);
      setText(current.keywords.join("\n"));
      setConflict(false);
      setError("");
    } catch (reason) {
      setError(errorText(reason, "Не удалось получить актуальные настройки. Повторите загрузку."));
    } finally {
      setBusy(false);
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || conflict) return;
    const message = validate(keywords);
    if (message) return setError(message);
    setBusy(true);
    setError("");
    try {
      saved(await saveProject(companyId, catalog, base, { keywords, grid }, AbortSignal.timeout(20000), token));
    } catch (reason) {
      if (reason instanceof ApiError && reason.status < 500) {
        if (reason.status === 409) {
          setConflict(true);
          setError("Проект изменён. Скопируйте нужные фразы перед загрузкой актуальной версии.");
        } else {
          setError(errorText(reason, "Проверьте фразы и настройки сетки."));
        }
      } else {
        try {
          const current = await readProject(companyId, catalog, AbortSignal.timeout(20000));
          if (current && current.grid.size === grid.size && current.grid.radius_m === grid.radius_m
            && sameKeywords(current.keywords, keywords)) {
            return saved(current);
          }
          setConflict(!!current && current.config_version !== base?.config_version);
          setError("Сервер не подтвердил сохранение. Введённые настройки отличаются от сохранённых.");
        } catch (failure) {
          setError(errorText(failure, "Не удалось проверить сохранение. Сверьте настройки перед повтором."));
        }
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog title={base ? "Настройки проекта" : "Создать проект"} busy={busy} close={close}>
      <p>{catalogs[catalog]}{base && ` · Версия ${base.config_version}`}</p>
      <form onSubmit={submit}>
        <fieldset disabled={busy}>
          <label>Поисковые фразы
            <textarea rows={6} readOnly={conflict} value={text} onChange={event => setText(event.target.value)}
              placeholder={"кофейня рядом\nкофе с собой"} aria-describedby="hint" />
          </label>
          <p id="hint">По одной фразе на строку. От 1 до 50 уникальных фраз, до 200 символов в каждой.</p>
          <div className="geometry">
            <label>Сетка
              <select disabled={conflict} value={grid.size} onChange={event => setGrid({ ...grid, size: Number(event.target.value) })}>
                {[3, 5, 7].map(n => <option key={n} value={n}>{n} × {n}</option>)}
              </select>
            </label>
            <label>Радиус
              <select disabled={conflict} value={grid.radius_m} onChange={event => setGrid({ ...grid, radius_m: Number(event.target.value) })}>
                {[100, 200, 500, 1000, 2000, 10000].map(n => <option key={n} value={n}>{n} м</option>)}
              </select>
            </label>
          </div>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        <div className="actions">
          <button type="button" className="secondary" onClick={close} disabled={busy}>Отмена</button>
          {conflict
            ? <button type="button" disabled={busy} onClick={loadCurrent}>Открыть актуальную версию</button>
            : <button disabled={busy}>{busy ? "Сохраняем…" : "Сохранить"}</button>}
        </div>
      </form>
    </Dialog>
  );
}
