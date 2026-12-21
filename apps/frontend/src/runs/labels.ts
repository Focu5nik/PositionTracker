import type { Branch, Run } from "../api";

export const catalogs: Record<Run["catalog_code"], string> = {
  fake_maps: "Fake Maps", yandex_maps: "Яндекс Карты", "2gis_maps": "2ГИС",
};

export function branchLabel(id: number, branch?: Branch) {
  const name = branch?.name || `Филиал №${id}`;
  return branch?.address ? `${name} — ${branch.address}` : name;
}

export const statuses: Record<Run["status"], string> = {
  PENDING: "В очереди", RUNNING: "Выполняется", COMPLETED: "Завершён",
  PARTIAL_FAILED: "Частично завершён", FAILED: "Ошибка",
};
