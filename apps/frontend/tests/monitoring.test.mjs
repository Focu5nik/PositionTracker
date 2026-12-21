import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";
import { baseURL } from "./gateway-url.mjs";

let browser;
before(async () => { browser = await chromium.launch({ channel: "chrome" }); });
after(async () => browser?.close());

const project = {
  id: "project", catalog_code: "fake_maps", config_version: 1,
  grid: { size: 5, radius_m: 2000 }, keywords: ["кофейня рядом", "кофе с собой"],
};
const branches = [
  { id: 1, name: "Центр", is_active: true, fake_external_place_id: "one" },
  { id: 2, name: "Юг", is_active: false, fake_external_place_id: "two" },
  { id: 3, name: "Север", is_active: true, fake_external_place_id: null },
];
const button = (page, name) => page.getByRole("button", { name, exact: true });
const company = "/api/v1/companies/1/";

async function open(t, projects = [project]) {
  const page = await browser.newPage({
    baseURL,
    viewport: { width: 360, height: 640 },
  });
  t.after(() => page.context().close());
  page.setDefaultTimeout(15000);
  const state = { projects, branches, items: [], reads: 0, writes: [], invalid: [] };
  await page.route("**/api/**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const respond = (json, status = 200) => route.fulfill({ json, status });
    if (path === "/api/v1/companies") return respond([{ id: 1, name: "Coffee Demo", is_owner: true }]);
    if (path === "/api/v1/auth/csrf") return respond({ csrfToken: "fixture" });
    if (req.method() === "GET") {
      if (path === company + "tracking-projects") return respond(await state.projects);
      if (path === company + "locations") return respond(await state.branches);
      if (path === company + "tracking-runs") {
        state.reads++;
        return respond({ company_id: 1, items: await state.items, next_cursor: null });
      }
    } else if (state.write && req.headers()["x-csrftoken"] === "fixture") {
      const entry = { path, method: req.method(), body: req.postDataJSON(), key: req.headers()["idempotency-key"] };
      state.writes.push(entry);
      return state.write(entry, respond);
    }
    state.invalid.push(path);
    await route.abort();
  });
  t.after(() => assert.deepEqual(state.invalid, []));
  await page.goto("/monitoring/");
  await page.getByText("Пока нет запусков.").waitFor();
  return { page, state };
}

test("Yandex project, explicit selection and address with no fake listing", async t => {
  const { page, state } = await open(t);
  const target = { ...project, catalog_code: "yandex_maps", id: "yandex", keywords: ["магазин"] };
  state.branches = [
    { ...branches[2], name: "Светофор", address: "Минск, Казинца, 6а", catalogs: ["yandex_maps"] },
    { ...branches[0], name: "Светофор", address: "Минск, Козлова, 5", catalogs: ["fake_maps"] },
  ];
  state.write = ({ body }, respond) => {
    if (body.catalog_code) {
      state.projects = [project, target];
      return respond(target, 201);
    }
    return respond({ runs: [{ catalog_code: "fake_maps", run_id: "wrong" },
      { catalog_code: "yandex_maps", run_id: "real-catalog" }] }, 202);
  };
  await page.getByLabel("Источник проекта").selectOption("yandex_maps");
  await button(page, "Создать проект").click();
  await page.getByLabel("Поисковые фразы").fill("магазин");
  await button(page, "Сохранить").click();
  await button(page, "Новый запуск").click();
  const launch = button(page, "Запустить замер");
  await page.getByLabel(/Козлова.*Нет карточки/).check();
  assert.ok(await launch.isDisabled());
  await page.getByLabel(/Козлова/).uncheck();
  await page.getByLabel(/Светофор.*Казинца/).check();
  await page.getByText("Ожидается проверок 25").waitFor();
  await launch.click();
  await page.getByText("Запуск принят.", { exact: true }).waitFor();
  assert.equal(await page.getByText("real-catalog").count(), 0);
  assert.equal(state.writes[0].body.catalog_code, "yandex_maps");
  assert.deepEqual(state.writes[1].body, { catalogs: ["yandex_maps"], location_ids: [3] });
});

test("validate normalized keywords and create only Fake Maps at the 50 phrase boundary", async t => {
  const { page, state } = await open(t, [{ ...project, catalog_code: "yandex_maps" }]);
  await button(page, "Создать проект").click();
  const text = page.getByLabel("Поисковые фразы");
  const phrases = Array.from({ length: 50 }, (_, i) => "фраза " + i);
  for (const [value, expected] of [
    ["  ", "каждой строке"], ["a\n\nb", "каждой строке"], ["кофе   тут\n кофе тут ", "повторяться"],
    ["а".repeat(201), "200 символов"], [[...phrases, "ещё"].join("\n"), "50 фраз"],
  ]) {
    await text.fill(value);
    await button(page, "Сохранить").click();
    assert.ok((await page.getByRole("alert").innerText()).includes(expected));
  }
  assert.equal(state.writes.length, 0);
  state.write = ({ body }, respond) => respond({ ...project, ...body }, 201);
  phrases[0] = "😀".repeat(200);
  await text.fill(phrases.join("\n").replace("фраза 1", "  фраза   1  "));
  await page.getByLabel("Сетка").selectOption("7");
  await page.getByLabel("Радиус").selectOption("10000");
  await button(page, "Сохранить").click();
  await page.getByText("Настройки проекта сохранены.").waitFor();
  await page.getByText(/Фраз в проекте — 50 · Сетка 7 × 7/).waitFor();
  assert.equal(state.writes.length, 1);
  assert.deepEqual(state.writes[0], {
    method: "POST", path: company + "tracking-projects", key: undefined,
    body: { catalog_code: "fake_maps", keywords: phrases, grid: { size: 7, radius_m: 10000 } },
  });
});

test("PATCH preserves draft on 422 and verifies an uncertain write without resubmitting", async t => {
  const { page, state } = await open(t);
  await button(page, "Настройки проекта").click();
  const text = page.getByLabel("Поисковые фразы");
  await text.fill("чай\nвода");
  state.write = (_, respond) => respond({}, 422);
  await button(page, "Сохранить").click();
  await page.getByText("Проверьте фразы и настройки сетки.").waitFor();
  assert.equal(await text.inputValue(), "чай\nвода");
  state.write = (_, respond) => {
    state.projects = [{ ...project, config_version: 2, keywords: ["вода", "чай"] }];
    return respond({}, 504);
  };
  await button(page, "Сохранить").click();
  await page.getByText("Настройки проекта сохранены.").waitFor();
  assert.equal(state.writes.length, 2);
  assert.deepEqual(state.writes[1], {
    method: "PATCH", path: company + "tracking-projects/project", key: undefined,
    body: { config_version: 1, keywords: ["чай", "вода"] },
  });
});

test("active selection, missing listing, double click, retry and manual history refresh", async t => {
  const { page, state } = await open(t);
  await button(page, "Новый запуск").click();
  await page.getByText("Ожидается проверок 50").waitFor();
  assert.equal(await page.getByText("Юг").count(), 0);
  const launch = button(page, "Запустить замер");
  await page.getByLabel("Все активные филиалы").uncheck();
  assert.ok(await launch.isDisabled());
  await page.getByLabel("Центр").check();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
  const item = { run_id: "first", catalog_code: "fake_maps", status: "PENDING", accepted_at: new Date().toISOString() };
  let release;
  const wait = new Promise(resolve => { release = resolve; });
  state.write = async (_, respond) => {
    await wait;
    return respond({}, 504);
  };
  await launch.dblclick();
  assert.ok(await button(page, "Отправляем…").isDisabled());
  release();
  await button(page, "Повторить отправку").waitFor();
  assert.equal(state.writes.length, 1);
  assert.ok(await page.getByLabel("Центр").isDisabled());
  state.write = (_, respond) => {
    state.items = [item];
    return respond({ runs: [{ catalog_code: "2gis_maps", run_id: "other" }, item] }, 202);
  };
  await button(page, "Повторить отправку").click();
  await page.getByRole("listitem").getByText("В очереди").waitFor();
  await page.getByText("Запуск принят.", { exact: true }).waitFor();
  assert.equal(state.reads, 2);
  assert.ok(state.writes[0].key);
  assert.deepEqual(state.writes[0].body, { catalogs: ["fake_maps"], location_ids: [1] });
  assert.deepEqual(state.writes[0], state.writes[1]);
  item.status = "PARTIAL_FAILED";
  await button(page, "Обновить").click();
  await page.getByRole("listitem").getByText("Частично завершён").waitFor();
  await button(page, "Новый запуск").click();
  item.run_id = "second";
  await launch.click();
  await page.getByRole("dialog").waitFor({ state: "hidden" });
  assert.notEqual(state.writes[2].key, state.writes[0].key);
  assert.deepEqual(state.writes[2].body, { catalogs: ["fake_maps"] });
});

test("accepted run cancels an older history read and refetches exactly once", async t => {
  const { page, state } = await open(t);
  const gate = Promise.withResolvers();
  state.items = gate.promise;
  const started = page.waitForRequest("**/tracking-runs");
  await button(page, "Обновить").click();
  await started;
  const aborted = page.waitForEvent("requestfailed", req => req.method() === "GET" && req.url().endsWith("/tracking-runs"));
  const run = { run_id: "new", catalog_code: "fake_maps", status: "PENDING", accepted_at: new Date().toISOString() };
  state.write = (_, respond) => {
    state.items = [run];
    return respond({ runs: [run] }, 202);
  };
  await button(page, "Новый запуск").click();
  await button(page, "Запустить замер").click();
  await page.getByRole("listitem").getByText("В очереди").waitFor();
  gate.resolve([]);
  await aborted;
  assert.equal(state.reads, 3);
  assert.equal(await page.getByRole("listitem").count(), 1);
});

test("accepted run hidden by the current filters offers a reset", async t => {
  const { page, state } = await open(t);
  await page.getByRole("combobox", { name: "Каталог" }).selectOption("yandex_maps");
  await page.getByText("Нет запусков с такими фильтрами.").waitFor();
  const run = { run_id: "hidden", catalog_code: "fake_maps", status: "PENDING", accepted_at: new Date().toISOString() };
  state.write = (_, respond) => respond({ runs: [run] }, 202);
  await button(page, "Новый запуск").click();
  await button(page, "Запустить замер").click();
  await page.getByText(/Новый запуск не виден/).waitFor();
  assert.equal(state.reads, 3);
  state.items = [run];
  await button(page, "Сбросить фильтры").click();
  await page.getByRole("listitem").getByText("В очереди").waitFor();
});

test("reopening a launch checks project and branches concurrently before allowing submission", async t => {
  const { page, state } = await open(t);
  await button(page, "Новый запуск").click();
  await button(page, "Запустить замер").waitFor();
  await button(page, "Закрыть").click();
  const projects = Promise.withResolvers();
  const locations = Promise.withResolvers();
  state.projects = projects.promise;
  state.branches = locations.promise;
  const started = Promise.all([page.waitForRequest("**/tracking-projects"), page.waitForRequest("**/locations")]);
  await button(page, "Новый запуск").click();
  await started;
  await page.getByText("Ожидается проверок 50").waitFor();
  assert.equal(await page.getByText(/Загружаем/).count(), 0);
  assert.ok(await button(page, "Проверяем данные…").isDisabled());
  assert.ok(await page.getByLabel("Центр").isDisabled());
  locations.resolve([branches[0]]);
  await page.getByLabel("Север").waitFor({ state: "detached" });
  assert.ok(await button(page, "Проверяем данные…").isDisabled());
  projects.resolve([{ ...project, config_version: 2, keywords: ["новая"] }]);
  await page.getByText("Ожидается проверок 25").waitFor();
  assert.ok(await button(page, "Запустить замер").isEnabled());
  assert.equal(state.writes.length, 0);
});

test("no active branches and a stale selection cannot produce a receipt", async t => {
  const { page, state } = await open(t);
  state.branches = [branches[1]];
  await button(page, "Новый запуск").click();
  await page.getByText("Нет активных филиалов.").waitFor();
  assert.equal(await button(page, "Запустить замер").count(), 0);
  await button(page, "Закрыть").click();
  state.branches = branches;
  state.write = (_, respond) => respond({}, 422);
  await button(page, "Новый запуск").click();
  await button(page, "Запустить замер").click();
  await page.getByText(/Проверьте данные филиалов/).waitFor();
  assert.equal(state.reads, 1);
});
