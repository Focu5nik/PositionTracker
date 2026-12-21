import { useId, useState } from "react";
import type { Settings } from "../api";

const plurals = new Intl.PluralRules("ru");

export function RunSettings({ settings }: { settings?: Settings | null }) {
  const [expanded, setExpanded] = useState(false);
  const restId = useId();
  if (!settings) return <p>Настройки запуска недоступны</p>;

  const { grid, keywords } = settings;
  const rest = keywords.slice(2);
  const category = plurals.select(rest.length);
  const noun = category === "one" ? "фраза" : category === "few" ? "фразы" : "фраз";
  const radius = grid.radius_m >= 1000 ? `${grid.radius_m / 1000} км` : `${grid.radius_m} м`;
  return (
    <div className="run-settings">
      <p>Сетка {grid.size} × {grid.size} · Радиус {radius}</p>
      <div className="run-phrase-preview">{keywords.slice(0, 2).map(text => <span key={text}>{text}</span>)}</div>
      {rest.length > 0 && <>
        <ul className="run-phrase-rest" id={restId} hidden={!expanded}>
          {rest.map(text => <li key={text}>{text}</li>)}
        </ul>
        <button type="button" className="phrase-toggle" aria-expanded={expanded} aria-controls={restId}
          onClick={() => setExpanded(value => !value)}>
          {expanded ? "Свернуть" : `Ещё ${rest.length} ${noun}`}
        </button>
      </>}
    </div>
  );
}
