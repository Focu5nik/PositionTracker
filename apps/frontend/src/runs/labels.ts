import type { Run } from "../api";

export const catalogs: Record<Run["catalog_code"], string> = {
  fake_maps: "Fake Maps", yandex_maps: "Яндекс Карты", "2gis_maps": "2ГИС",
};

export const statuses: Record<Run["status"], string> = {
  PENDING: "В очереди", RUNNING: "Выполняется", COMPLETED: "Завершён",
  PARTIAL_FAILED: "Частично завершён", FAILED: "Ошибка",
};
