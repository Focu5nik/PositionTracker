import { statistics, type Grid } from "./points";

type Props = { grid: Grid; keyword: string; choose: (id: string) => void };

export function PhraseTable({ grid, keyword, choose }: Props) {
  return (
    <div className="panel phrases">
      <div className="bar">
        <h2>Показатели по фразам</h2>
        <span>Точек в филиале — {grid.markers.length}</span>
      </div>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="Показатели выбранного филиала">
        <table>
          <thead>
            <tr><th>Поисковая фраза</th><th>Средняя позиция</th><th>Топ-3</th><th>Топ-10</th><th>Покрытие</th></tr>
          </thead>
          <tbody>
            {grid.phrases.map(({ keyword_id, text, values }) => (
              <tr key={keyword_id} className={keyword === keyword_id ? "current" : ""}
                onClick={() => choose(keyword_id)}>
                <th scope="row"><button aria-pressed={keyword === keyword_id}>{text}</button></th>
                {statistics(values).map((value, i) => <td key={i}>{value}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
