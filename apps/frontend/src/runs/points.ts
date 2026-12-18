type Address = { row_no: number; col_no: number };
type Keyword = { keyword_id: string; text: string };
type Cell = Address & {
  state: "MEASURED" | "PENDING" | "FAILED";
  outcome: "FOUND" | "NOT_FOUND" | "NO_DATA" | "AMBIGUOUS" | null;
  rank: number | null;
};

export type GridReport = {
  run_id: string;
  keywords: Keyword[];
  skipped_location_ids: number[];
  grids: {
    location_id: number;
    grid_id: string;
    grid_size: number;
    radius_m: number;
    points: (Address & { latitude: number; longitude: number })[];
    keyword_results: { keyword_id: string; cells: Cell[] }[];
  }[];
};

export class InconsistentReport extends Error {}

export const signs = {
  NOT_FOUND: { symbol: "∅", label: "Вне проверенного топа", tone: "absent" },
  NO_DATA: { symbol: "?", label: "Недостаточно данных", tone: "unknown" },
  AMBIGUOUS: { symbol: "≈", label: "Несколько совпадений", tone: "unknown" },
  FAILED: { symbol: "!", label: "Техническая ошибка", tone: "error" },
};

function measurement(cell: Cell) {
  if (cell.state === "FAILED") return "FAILED";
  if (cell.state !== "MEASURED" || !cell.outcome) throw new InconsistentReport();
  if (cell.outcome !== "FOUND") return cell.outcome;
  if (!Number.isInteger(cell.rank) || !cell.rank || cell.rank < 1) throw new InconsistentReport();
  return cell.rank;
}

type Measurement = ReturnType<typeof measurement>;

export function describe(value: Measurement) {
  if (typeof value !== "number") return signs[value];
  return { symbol: String(value), label: "Позиция " + value, tone: value <= 3 ? "best" : value <= 10 ? "good" : "low" };
}

function address({ row_no, col_no }: Address) {
  return String.fromCharCode(65 + row_no) + (col_no + 1);
}

export function buildGrids(report: GridReport) {
  return report.grids.map(grid => {
    const { grid_id, location_id, grid_size, radius_m, keyword_results, points } = grid;
    if (!report.keywords?.length || ![3, 5, 7].includes(grid_size) || points.length !== grid_size ** 2) {
      throw new InconsistentReport();
    }
    const key = [report.run_id, location_id, grid_id].join("/");
    const results = new Map(keyword_results.map(row => [row.keyword_id, row.cells]));
    const phrases = report.keywords.map(keyword => {
      const cells = results.get(keyword.keyword_id);
      if (!cells || cells.length !== points.length) throw new InconsistentReport();
      const values = new Map<string, Measurement>(cells.map(cell => [address(cell), measurement(cell)]));
      return { ...keyword, values };
    });
    const ordered = [...points].sort((a, b) => a.row_no - b.row_no || a.col_no - b.col_no);
    const markers = ordered.map((point, index) => {
      const name = address(point);
      if (point.row_no !== Math.floor(index / grid_size) || point.col_no !== index % grid_size) {
        throw new InconsistentReport();
      }
      const values = new Map<string, Measurement>(phrases.map(phrase => {
        const value = phrase.values.get(name);
        if (value === undefined) throw new InconsistentReport();
        return [phrase.keyword_id, value];
      }));
      return { key: key + "/" + name, name, lat: point.latitude, lng: point.longitude, values };
    });
    return { key, location_id, grid_size, radius_m, phrases, markers, center: markers[Math.floor(markers.length / 2)] };
  });
}

export type Grid = ReturnType<typeof buildGrids>[number];

export function metric(value: number | null, percent = false) {
  if (value === null) return "—";
  return value.toLocaleString("ru-RU", { maximumFractionDigits: percent ? 2 : 4 }) + (percent ? " %" : "");
}

export function statistics(values: Map<string, Measurement>) {
  const cells = [...values.values()];
  const ranks = cells.filter(value => typeof value === "number");
  const valid = ranks.length + cells.filter(value => value === "NOT_FOUND").length;
  const top = (limit: number) => metric(valid ? 100 * ranks.filter(rank => rank <= limit).length / valid : null, true);
  return [
    metric(ranks.length ? ranks.reduce((sum, rank) => sum + rank, 0) / ranks.length : null),
    top(3), top(10), metric(cells.length ? 100 * valid / cells.length : null, true),
  ];
}
