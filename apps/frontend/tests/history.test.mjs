import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";
import { baseURL } from "./gateway-url.mjs";
import { localTiles, mobileWidth } from "./tiles.mjs";

let browser;
before(async () => { browser = await chromium.launch({ channel: "chrome" }); });
after(async () => browser?.close());

const button = (page, name) => page.getByRole("button", { name, exact: true });
const select = (page, name) => page.getByRole("combobox", { name });
let runCount = 0;
const run = (status = "COMPLETED") => ({
  run_id: randomUUID(), accepted_at: "2026-03-29T11:00:00Z", catalog_code: "fake_maps", status,
  settings: { grid: { size: 5, radius_m: 2000 }, keywords: ["Фраза запуска " + ++runCount] },
});
const runRow = (page, item) => page.locator(".history > ul > li").filter({
  has: page.getByText(item.settings.keywords[0], { exact: true }),
});
const historyPath = "/monitoring/?company_id=1";
const direct = item => historyPath + "&run_id=" + item.run_id;
const at = (page, ms) => page.clock.setFixedTime(new Date(Date.parse("2026-03-30T12:00:00Z") + ms));

async function setup(t, item = run()) {
  const page = await browser.newPage({
    baseURL,
    timezoneId: "Europe/Berlin",
    hasTouch: true,
  });
  t.after(() => page.context().close());
  page.setDefaultTimeout(15000);
  const state = {
    requests: [], reports: [], details: 0, tiles: 0,
    companies: [{ id: 1, name: "Coffee Demo", is_owner: true }],
    history: () => ({ items: [item] }),
    detail: () => ({
      ...item, config: { company_id: 1, locations: [], grid: item.settings.grid,
        keywords: item.settings.keywords.map(text => ({ keyword_id: text, text })) }, skipped_location_ids: [],
      check_count: 150, failed_check_count: 150, succeeded_check_count: 0,
    }),
    header: () => ({
      run_id: item.run_id, company_id: 1, report_status: item.status, catalog_code: item.catalog_code,
    }),
    summary: () => ({
      ...state.header(), total_checks: 150, valid_checks: 147, failed_checks: 0,
      data_quality_excluded: 3, avg_found_rank: 5.0138, coverage_pct: 98, top3_pct: 2.04, top10_pct: 97.96,
    }),
    grid: () => ({ ...state.header(), grids: [] }),
  };
  await page.route("**/*", async route => {
    const { pathname, searchParams, hostname } = new URL(route.request().url());
    if (hostname !== "127.0.0.1") {
      state.tiles++;
      return route.abort();
    }
    if (!pathname.startsWith("/api/")) return route.continue();
    const reply = json => typeof json === "number" ? route.fulfill({ status: json }) : route.fulfill({ json });
    if (pathname === "/api/v1/companies") return reply(state.companies);
    const [, id, path] = pathname.match(/^\/api\/v1\/companies\/(\d+)\/(.+)$/) ?? [];
    if (path === "tracking-projects") return reply(await state.projects?.() ?? []);
    if (path === "locations") return reply(state.branches ?? [{ id: 101, name: "Центр", is_active: true }]);
    if (path === "tracking-runs") {
      const params = Object.fromEntries(searchParams);
      state.requests.push(params);
      const data = await state.history(params, Number(id));
      return reply(typeof data === "number" ? data : { company_id: Number(id), next_cursor: null, ...data });
    }
    if (path === "tracking-runs/" + item.run_id) {
      state.details++;
      return reply(await state.detail());
    }
    for (const part of ["summary", "grid"]) {
      if (path === "tracking-runs/" + item.run_id + "/" + part) {
        state.reports.push(part);
        return reply(await state[part]());
      }
    }
    return reply(404);
  });
  return { page, state, item };
}

test("history and direct reports show saved settings and expand phrases in place", async t => {
  const { page, state, item } = await setup(t);
  const settings = { grid: { size: 7, radius_m: 500 }, keywords: [
    "Очень длинная фраза " + "я".repeat(180), "продуктовый магазин", "магазин рядом", "магазин в центре",
  ] };
  item.settings = settings;
  const twoPhrases = run("PENDING");
  twoPhrases.settings.keywords.push("вторая фраза");
  const legacy = { ...run("PENDING"), settings: null };
  state.history = () => ({ items: [item, twoPhrases, legacy] });
  state.projects = () => [{ id: "current", config_version: 2, catalog_code: "fake_maps",
    grid: { size: 3, radius_m: 1000 }, keywords: ["Новая фраза проекта"] }];
  await page.setViewportSize({ width: 360, height: 640 });
  await page.goto(historyPath);
  const row = runRow(page, item);
  await row.getByText("Сетка 7 × 7 · Радиус 500 м").waitFor();
  await row.getByText(settings.keywords[1], { exact: true }).waitFor();
  assert.equal(await runRow(page, twoPhrases).getByRole("button", { name: /Ещё/ }).count(), 0);
  await page.getByText("Настройки запуска недоступны").waitFor();
  assert.equal(await page.getByText(item.run_id, { exact: true }).count(), 0);
  assert.equal(await page.getByText("ID запуска").count(), 0);

  async function checkTextControl(control, previous) {
    const [bounds, preceding] = await Promise.all([control.boundingBox(), previous.boundingBox()]);
    assert.ok(bounds && preceding);
    assert.ok(Math.abs(bounds.x - preceding.x) < 1);
    assert.ok(bounds.y >= preceding.y + preceding.height - 1);
    const style = await control.evaluate(node => {
      const { textDecorationLine, backgroundColor, lineHeight } = getComputedStyle(node);
      return { textDecorationLine, backgroundColor, lineHeight: Number.parseFloat(lineHeight) };
    });
    assert.equal(style.textDecorationLine, "underline");
    assert.equal(style.backgroundColor, "rgba(0, 0, 0, 0)");
    assert.ok(bounds.height <= style.lineHeight + 1);
  }

  async function checkDisclosure(block) {
    const more = button(block, "Ещё 2 фразы");
    const second = block.getByText(settings.keywords[1], { exact: true });
    const last = block.getByText(settings.keywords[3], { exact: true });
    assert.equal(await more.getAttribute("aria-expanded"), "false");
    assert.equal(await last.isVisible(), false);
    await checkTextControl(more, second);
    await more.press("Enter");
    const collapse = button(block, "Свернуть");
    assert.equal(await collapse.getAttribute("aria-expanded"), "true");
    await block.getByText(settings.keywords[2], { exact: true }).waitFor();
    await last.waitFor();
    await checkTextControl(collapse, last);
    assert.ok(await collapse.evaluate(node => node === document.activeElement));
    assert.equal(await mobileWidth(page), 360);
    await collapse.press("Space");
    await last.waitFor({ state: "hidden" });
    assert.ok(await more.evaluate(node => node === document.activeElement));
  }
  await checkDisclosure(row);
  assert.equal(state.details, 0);
  assert.equal(state.requests.length, 1);
  await button(row, "Открыть").click();
  assert.equal(new URL(page.url()).searchParams.get("run_id"), item.run_id);
  await page.reload();
  const report = page.locator(".report");
  await report.getByText("Сетка 7 × 7 · Радиус 500 м").waitFor();
  await report.getByText(settings.keywords[0], { exact: true }).waitFor();
  assert.equal(await page.getByText(item.run_id, { exact: true }).count(), 0);
  await checkDisclosure(report);
});

test("dashboard request counts for repeated navigation, refresh and launch previews", async t => {
  const { page, state } = await setup(t);
  await at(page, 0);
  await localTiles(page);
  state.projects = () => [{ id: "p", catalog_code: "fake_maps", config_version: 1,
    keywords: ["рядом"], grid: { size: 3, radius_m: 2000 } }];
  state.grid = () => ({ ...state.header(), grids: [branch(3, 101)], skipped_location_ids: [],
    keywords: [{ keyword_id: "a", text: "рядом" }, { keyword_id: "b", text: "с собой" }] });
  const counts = {};
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (!path.startsWith("/api/")) return;
    const name = path.split("/").pop().replace(/^[\da-f-]{36}$/, "details");
    counts[name] = (counts[name] ?? 0) + 1;
  });
  await page.goto(historyPath);
  await button(page, "Новый запуск").waitFor();
  await button(page, "Открыть").waitFor();
  for (let i = 0; i < 2; i++) {
    await button(page, "Открыть").click();
    await page.getByText("Центр", { exact: true }).waitFor({ state: "attached" });
    await button(page, "К истории").click();
    await page.locator('ul[aria-busy="false"]').waitFor();
  }
  for (const status of ["COMPLETED", "", "COMPLETED", ""]) {
    await select(page, "Статус").selectOption(status);
    await page.locator('ul[aria-busy="false"]').waitFor();
  }
  const refreshed = page.waitForResponse("**/tracking-runs");
  await button(page, "Обновить").click();
  await refreshed;
  await page.locator('ul[aria-busy="false"]').waitFor();
  for (let i = 0; i < 2; i++) {
    await button(page, "Новый запуск").click();
    await button(page, "Запустить замер").waitFor();
    await button(page, "Закрыть").click();
  }
  t.diagnostic(JSON.stringify({ counts, total: Object.values(counts).reduce((a, b) => a + b, 0) }));
  assert.deepEqual(counts, {
    companies: 1, "tracking-projects": 3, "tracking-runs": 3, details: 2, summary: 1, grid: 1, locations: 3,
  });
});

test("five openings of one partial report check access every time", async t => {
  const { page, state } = await setup(t, run("PARTIAL_FAILED"));
  await at(page, 0);
  await page.goto(historyPath);
  for (let i = 0; i < 5; i++) {
    await button(page, "Открыть").click();
    await page.getByText(/Часть проверок/).waitFor();
    await page.getByText("147 / 150").waitFor();
    await button(page, "К истории").click();
  }
  t.diagnostic(JSON.stringify({ details: state.details, parts: state.reports, total: state.details + state.reports.length }));
  assert.equal(state.details, 5);
  assert.deepEqual([...state.reports].sort(), ["grid", "summary"]);
});

test("cached results stay hidden during access checks and are discarded on 403", async t => {
  const { page, state, item } = await setup(t);
  await localTiles(page);
  const original = state.detail;
  state.grid = () => ({ ...state.header(), grids: [branch(3, 101)], skipped_location_ids: [],
    keywords: [{ keyword_id: "a", text: "рядом" }, { keyword_id: "b", text: "с собой" }] });
  await page.goto(direct(item));
  await page.locator(".pin.chosen").waitFor();
  await button(page, "К истории").click();
  const gate = Promise.withResolvers();
  state.detail = () => gate.promise;
  const started = page.waitForRequest("**/tracking-runs/" + item.run_id);
  await button(page, "Открыть").click();
  await started;
  await button(page, "Открываем…").waitFor();
  assert.equal(await page.locator(".grid-map, .report").count(), 0);
  gate.resolve(403);
  await page.getByText(/Сессия истекла/).waitFor();
  assert.equal(await page.locator(".grid-map, .report").count(), 0);
  assert.equal(state.reports.length, 2);
  state.detail = original;
  await button(page, "Повторить").click();
  await page.locator(".pin.chosen").waitFor();
  assert.equal(state.details, 3);
  assert.equal(state.reports.length, 4);
});

test("a cached report cannot override a new active status", async t => {
  const { page, state, item } = await setup(t);
  await page.goto(direct(item));
  await page.getByText("Итоги запуска").waitFor();
  await button(page, "К истории").click();
  await button(page, "Открыть").waitFor();
  item.status = "RUNNING";
  await button(page, "Открыть").click();
  await page.getByText("Замер ещё выполняется").waitFor();
  assert.equal(await page.getByText("Итоги запуска").count(), 0);
  assert.equal(state.details, 2);
  assert.equal(state.reports.length, 2);
});

test("leaving before grid completion cancels the request and never caches the summary alone", async t => {
  const { page, state, item } = await setup(t);
  const gate = Promise.withResolvers();
  const original = state.grid;
  state.grid = () => gate.promise;
  await page.goto(historyPath);
  const grid = page.waitForRequest("**/grid");
  const summary = page.waitForResponse("**/summary");
  await button(page, "Открыть").click();
  await Promise.all([grid, summary]);
  const aborted = page.waitForEvent("requestfailed", req => req.url().endsWith("/grid"));
  await page.goBack();
  await button(page, "Открыть").waitFor();
  state.grid = original;
  gate.resolve(original());
  await aborted;
  await button(page, "Открыть").click();
  await page.getByText("Итоги запуска").waitFor();
  assert.equal(new URL(page.url()).searchParams.get("run_id"), item.run_id);
  assert.deepEqual([...state.reports].sort(), ["grid", "grid", "summary", "summary"]);
});

test("unused report expires after 30 minutes and reopening restarts its lifetime", async t => {
  const { page, state } = await setup(t);
  await page.clock.install();
  await page.goto(historyPath);
  for (const [minutes, reads] of [[0, 2], [29, 2], [29, 2], [31, 4]]) {
    if (minutes) await page.clock.fastForward(minutes * 60_000);
    await button(page, "Открыть").click();
    await page.getByText("Итоги запуска").waitFor();
    assert.equal(state.reports.length, reads);
    await button(page, "К истории").click();
    await button(page, "Открыть").waitFor();
  }
  assert.equal(state.details, 4);
});

test("history stays visible until the report is ready and revalidates on return after expiry", async t => {
  const { page, state, item } = await setup(t);
  await at(page, 0);
  await page.goto(historyPath);
  await button(page, "Создать проект").waitFor();
  const detail = state.detail();
  const gate = Promise.withResolvers();
  state.detail = () => gate.promise;
  await button(page, "Открыть").click();
  await button(page, "Открываем…").waitFor();
  assert.ok(await runRow(page, item).isVisible());
  gate.resolve(detail);
  await page.getByText("Итоги запуска").waitFor();

  const projects = Promise.withResolvers();
  const history = Promise.withResolvers();
  state.projects = () => projects.promise;
  state.history = () => history.promise;
  await at(page, 30_000);
  const reads = Promise.all([page.waitForRequest("**/tracking-runs"), page.waitForRequest("**/tracking-projects")]);
  await button(page, "К истории").click();
  await reads;
  await runRow(page, item).waitFor();
  await button(page, "Создать проект").waitFor();
  assert.equal(await page.getByText(/Загружаем/).count(), 0);
  projects.resolve([]);
  history.resolve({ items: [item] });
  await page.locator('ul[aria-busy="false"]').waitFor();
  assert.equal(await page.getByRole("listitem").count(), 1);
  assert.equal(state.requests.length, 2);
});

test("refresh retains rows on timeout, replaces them on retry and clears them on forbidden", async t => {
  const { page, state, item } = await setup(t);
  await page.goto(historyPath);
  await runRow(page, item).waitFor();
  const gate = Promise.withResolvers();
  state.history = () => gate.promise;
  await button(page, "Обновить").click();
  await page.locator('ul[aria-busy="true"]').waitFor();
  assert.ok(await runRow(page, item).isVisible());
  gate.resolve(504);
  await page.getByRole("alert").waitFor();
  assert.ok(await runRow(page, item).isVisible());
  const next = run();
  state.history = () => ({ items: [next] });
  await button(page, "Повторить").click();
  await runRow(page, next).waitFor();
  assert.equal(await page.getByRole("listitem").count(), 1);
  state.history = () => 403;
  await button(page, "Обновить").click();
  await page.getByText(/Сессия истекла/).waitFor();
  assert.equal(await page.getByRole("listitem").count(), 0);
});

test("changing filters during report loading cancels navigation and reuses only matching rows", async t => {
  const { page, state, item } = await setup(t);
  await at(page, 0);
  const failed = run("FAILED");
  const gate = Promise.withResolvers();
  state.detail = () => gate.promise;
  state.history = params => ({ items: [params.status ? failed : item] });
  await page.goto(historyPath);
  const started = page.waitForRequest("**/tracking-runs/" + item.run_id);
  await button(page, "Открыть").click();
  await started;
  const aborted = page.waitForEvent("requestfailed", req => req.url().endsWith(item.run_id));
  await select(page, "Статус").selectOption("FAILED");
  await runRow(page, failed).waitFor();
  gate.resolve(404);
  await aborted;
  assert.equal(new URL(page.url()).searchParams.has("run_id"), false);
  const refresh = Promise.withResolvers();
  state.history = () => refresh.promise;
  await at(page, 10_000);
  await button(page, "Сбросить фильтры").click();
  await runRow(page, item).waitFor();
  assert.equal(await runRow(page, failed).count(), 0);
  refresh.resolve({ items: [] });
  await page.getByText("Пока нет запусков.").waitFor();
});

test("return at 9999 ms reuses history, return at 10000 ms refreshes only history", async t => {
  const { page, state, item } = await setup(t);
  let projectReads = 0;
  state.projects = () => { projectReads++; return []; };
  await at(page, 0);
  await page.goto(historyPath);
  await button(page, "Создать проект").waitFor();
  for (const ms of [9999, 10000]) {
    await button(page, "Открыть").click();
    await page.getByText("Итоги запуска").waitFor();
    await at(page, ms);
    if (ms === 10000) state.history = () => ({ items: [] });
    await button(page, "К истории").click();
    if (ms === 9999) await runRow(page, item).waitFor();
    else await page.getByText("Пока нет запусков.").waitFor();
    assert.equal(state.requests.length, ms === 9999 ? 1 : 2);
    assert.equal(projectReads, 1);
  }
});

test("refresh cancels a late next page and refetches only the first cursor", async t => {
  const { page, state, item } = await setup(t);
  const next = run();
  const gate = Promise.withResolvers();
  state.history = params => params.cursor ? gate.promise : { items: [item], next_cursor: "older" };
  await page.goto(historyPath);
  const started = page.waitForRequest("**/tracking-runs?cursor=older");
  await button(page, "Ещё").click();
  await started;
  state.history = () => ({ items: [next] });
  const aborted = page.waitForEvent("requestfailed", req => req.url().endsWith("cursor=older"));
  await button(page, "Обновить").click();
  await runRow(page, next).waitFor();
  gate.resolve({ items: [run()] });
  await aborted;
  assert.deepEqual(state.requests, [{}, { cursor: "older" }, {}]);
  assert.equal(await page.getByRole("listitem").count(), 1);
});

test("the seventh query evicts the oldest first page", async t => {
  const { page, state, item } = await setup(t);
  await page.goto(historyPath);
  await runRow(page, item).waitFor();
  for (let day = 1; day <= 6; day++) {
    const row = run();
    state.history = () => ({ items: [row] });
    await page.getByLabel("Дата с").fill("2026-03-0" + day);
    await runRow(page, row).waitFor();
  }
  const gate = Promise.withResolvers();
  state.history = () => gate.promise;
  await button(page, "Сбросить фильтры").click();
  await page.getByText("Загружаем историю…").waitFor();
  assert.equal(await page.getByRole("listitem").count(), 0);
  gate.resolve({ items: [item] });
  await runRow(page, item).waitFor();
});

test("a forbidden report discards snapshots before returning to history", async t => {
  const { page, state } = await setup(t);
  await page.goto(historyPath);
  await button(page, "Создать проект").waitFor();
  state.detail = () => 403;
  await button(page, "Открыть").click();
  await page.getByText(/Сессия истекла/).waitFor();
  const gate = Promise.withResolvers();
  state.projects = state.history = () => gate.promise;
  await button(page, "К истории").click();
  await page.getByText("Загружаем историю…").waitFor();
  assert.ok(await page.getByText("Загружаем проект…").isVisible());
  assert.equal(await page.getByRole("listitem").count(), 0);
  gate.resolve(403);
  await page.getByRole("alert").waitFor();
  assert.equal(await button(page, "Создать проект").count(), 0);
});

test("filters use local day boundaries, reset cursors and survive navigation", async t => {
  const { page, state, item } = await setup(t);
  await at(page, 0);
  const other = run("RUNNING");
  state.history = params => params.cursor ? { items: [other] } : { items: [item], next_cursor: "opaque+/_=" };
  await page.goto("/monitoring/");
  await button(page, "Ещё").click();
  await runRow(page, other).waitFor();
  assert.equal(state.requests.at(-1).cursor, "opaque+/_=");
  await select(page, "Каталог").selectOption("fake_maps");
  await select(page, "Статус").selectOption("COMPLETED");
  await page.getByLabel("Дата с").fill("2026-03-29");
  await page.getByLabel("Дата по").fill("2026-03-29");
  await button(page, "Открыть").click();
  await page.getByText("5,0138").waitFor();
  assert.deepEqual(state.requests.at(-1), {
    catalog_code: "fake_maps", status: "COMPLETED",
    accepted_from: "2026-03-29T00:00:00+01:00", accepted_before: "2026-03-30T00:00:00+02:00",
  });
  const url = new URL(page.url());
  assert.equal(url.searchParams.get("company_id"), "1");
  assert.equal(url.searchParams.get("run_id"), item.run_id);
  await page.reload();
  await page.getByText("147 / 150").waitFor();
  await page.goBack();
  await button(page, "Ещё").waitFor();
  assert.equal(await page.getByLabel("Дата с").inputValue(), "2026-03-29");
  assert.equal(await select(page, "Статус").inputValue(), "COMPLETED");
  await button(page, "Ещё").click();
  await runRow(page, other).waitFor();
  await button(page, "Обновить").click();
  await button(page, "Ещё").waitFor();
  assert.equal(state.requests.at(-1).cursor, undefined);
  assert.equal(state.requests.at(-1).status, "COMPLETED");
  const count = state.requests.length;
  await page.getByLabel("Дата по").fill("2026-03-28");
  await page.getByText(/Проверьте даты/).waitFor();
  assert.equal(state.requests.length, count);
  state.history = () => ({ items: [] });
  await at(page, 10_000);
  await page.getByLabel("Дата по").fill("2026-03-29");
  await page.getByText("Нет запусков с такими фильтрами.").waitFor();
  await button(page, "Сбросить фильтры").click();
  await page.getByText("Пока нет запусков.").waitFor();
  assert.deepEqual(state.requests.at(-1), {});
});

test("a failed next page retries the same cursor without dropping previous rows", async t => {
  const { page, state, item } = await setup(t);
  const next = run();
  state.history = params => params.cursor ? 504 : { items: [item], next_cursor: "next" };
  await page.goto(historyPath);
  await button(page, "Ещё").click();
  await page.getByText("Не удалось загрузить историю.").waitFor();
  await runRow(page, item).waitFor();
  state.history = () => ({ items: [next] });
  await button(page, "Повторить").click();
  await runRow(page, next).waitFor();
  assert.equal(await page.getByRole("listitem").count(), 2);
  assert.deepEqual(state.requests, [{}, { cursor: "next" }, { cursor: "next" }]);
});

for (const status of ["PENDING", "RUNNING"]) {
  test(status + " direct link returns to history and waits for manual refresh", async t => {
    const { page, state, item } = await setup(t, run(status));
    await page.goto(direct(item) + "&catalog_code=fake_maps");
    await page.getByText("Замер ещё выполняется").waitFor();
    await page.getByRole("listitem").waitFor();
    assert.equal(new URL(page.url()).searchParams.has("run_id"), false);
    assert.equal(state.requests[0].catalog_code, "fake_maps");
    assert.equal(await button(page, "Открыть").count(), 0);
    item.status = "COMPLETED";
    await page.waitForTimeout(1200);
    assert.equal(state.details, 1);
    assert.equal(state.tiles, 0);
    assert.deepEqual(state.reports, []);
    assert.equal(state.requests.length, 1);
    await button(page, "Обновить").click();
    await button(page, "Открыть").click();
    await page.getByText("98 %").waitFor();
    assert.equal(state.details, 2);
  });
}

for (const status of ["COMPLETED", "PARTIAL_FAILED", "FAILED"]) {
  test(status + " row and direct link verify details and show only applicable metrics", async t => {
    const { page, state, item } = await setup(t, run(status));
    await page.setViewportSize({ width: 360, height: 640 });
    if (status === "PARTIAL_FAILED") {
      const summary = state.summary();
      state.summary = () => ({ ...summary, failed_checks: 2, data_quality_excluded: 1, top3_pct: 0, avg_found_rank: null });
    }
    await page.goto(historyPath);
    await button(page, "Открыть").click();
    for (let attempt = 1; attempt <= 2; attempt++) {
      if (attempt === 2) await page.goto(direct(item));
      if (status === "FAILED") {
        await page.getByText(/С ошибкой — 150/).waitFor();
        assert.equal(await page.getByText("Средняя позиция").count(), 0);
        assert.deepEqual(state.reports, []);
      } else {
        await page.getByText("Итоги запуска").waitFor();
        assert.equal(state.reports.length, 2 * attempt);
        if (status === "PARTIAL_FAILED") {
          await page.getByText(/Часть проверок/).waitFor();
          await page.getByText(/Ошибок — 2/).waitFor();
          await page.getByText("0 %", { exact: true }).waitFor();
          await page.getByText("—", { exact: true }).waitFor();
        }
      }
      assert.equal(state.details, attempt);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
    }
    assert.equal(state.tiles, 0);
  });
}

test("stale or inconsistent reports are hidden, empty plans explain skips, 404 clears results", async t => {
  const { page, item, state } = await setup(t);
  const correct = state.grid;
  state.grid = () => ({ ...correct(), report_status: "RUNNING" });
  await page.goto(direct(item));
  await page.getByText(/не согласованы/).waitFor();
  assert.equal(await page.getByText("147 / 150").count(), 0);
  const grid = branch(3, 101);
  const cell = grid.keyword_results[0].cells[0];
  cell.state = "PENDING";
  state.grid = () => ({ ...correct(), grids: [grid], keywords: [{ keyword_id: "b", text: "рядом" }] });
  await button(page, "Повторить").click();
  await page.getByText(/не согласованы/).waitFor();
  cell.state = "MEASURED";
  cell.col_no = 1;
  await button(page, "Повторить").click();
  await page.getByText(/не согласованы/).waitFor();
  state.grid = () => ({ ...correct(), skipped_location_ids: [101] });
  const detail = state.detail();
  state.detail = () => ({
    ...detail, check_count: 0, skipped_location_ids: [101],
    config: { ...detail.config, locations: [{ location_id: 101, external_place_id: null }] },
  });
  state.summary = () => ({
    ...state.header(), total_checks: 0, valid_checks: 0, failed_checks: 0, data_quality_excluded: 0,
    avg_found_rank: null, coverage_pct: null, top3_pct: null, top10_pct: null,
  });
  await button(page, "Повторить").click();
  await page.getByText("Для этого запуска нет точек проверки.").waitFor();
  await page.getByText("Центр — нет карточки в каталоге").waitFor();
  assert.equal(state.tiles, 0);
  assert.equal(await page.locator(".grid-map").count(), 0);
  await button(page, "К истории").click();
  const reads = state.reports.length;
  const allowed = state.detail;
  state.detail = () => 404;
  await button(page, "Открыть").click();
  await page.getByText("Запуск недоступен").waitFor();
  assert.equal(await page.getByText("Итоги запуска").count(), 0);
  assert.equal(state.reports.length, reads);
  state.detail = allowed;
  await button(page, "Повторить").click();
  await page.getByText("Для этого запуска нет точек проверки.").waitFor();
  assert.equal(state.reports.length, reads + 2);
});

test("a delayed history response cannot repopulate another company", async t => {
  const { page, state, item } = await setup(t);
  const second = run();
  state.companies.push({ id: 2, name: "Вторая компания", is_owner: true });
  let release;
  state.history = (_, company) => company === 1
    ? new Promise(resolve => { release = () => resolve({ items: [item] }); })
    : { items: [second] };
  await page.goto(historyPath + "&status=COMPLETED");
  await page.getByText("Загружаем историю…").waitFor();
  await page.getByText("Сменить компанию").click();
  await page.getByText("Вторая компания").click();
  await runRow(page, second).waitFor();
  release();
  await button(page, "Обновить").click();
  await runRow(page, second).waitFor();
  assert.equal(await runRow(page, item).count(), 0);
  assert.deepEqual(state.requests.at(-1), {});
});

test("a stale filter request is cancelled and a changed run status blocks the report", async t => {
  const { page, state, item } = await setup(t);
  const old = run("FAILED");
  let release;
  state.history = params => params.status
    ? { items: [item] }
    : new Promise(resolve => { release = () => resolve({ items: [old] }); });
  const started = page.waitForRequest("**/tracking-runs");
  await page.goto(historyPath);
  await started;
  const aborted = page.waitForEvent("requestfailed", req => req.url().endsWith("/tracking-runs"));
  await select(page, "Статус").selectOption("COMPLETED");
  await runRow(page, item).waitFor();
  release();
  await aborted;
  assert.equal(await runRow(page, old).count(), 0);
  item.status = "RUNNING";
  await button(page, "Открыть").click();
  await page.getByText("Замер ещё выполняется").waitFor();
  assert.deepEqual(state.reports, []);
});

function branch(size, location_id) {
  const points = Array.from({ length: size ** 2 }, (_, index) => {
    const row_no = Math.floor(index / size);
    const col_no = index % size;
    return { row_no, col_no, latitude: 55.8 - row_no * .01, longitude: 37.6 + col_no * .018 + (location_id - 101) };
  });
  const cells = points.map(({ row_no, col_no }, index) => {
    const result = ["NOT_FOUND", "NO_DATA", "AMBIGUOUS", "FAILED"][index];
    return { row_no, col_no, state: result === "FAILED" ? "FAILED" : "MEASURED",
      outcome: result === "FAILED" ? null : result ?? "FOUND", rank: result ? null : [3, 4, 10, 11][index - 4] ?? 2 };
  });
  const empty = cells.map(cell => ({ ...cell, state: "MEASURED", outcome: "NO_DATA", rank: null }));
  return {
    grid_id: randomUUID(), location_id, grid_size: size, radius_m: 2000, points: points.reverse(),
    keyword_results: [{ keyword_id: "b", cells: empty }, { keyword_id: "a", cells: [...cells.slice(3), ...cells.slice(0, 3)] }],
  };
}

test("point card uses the marker palette for each phrase result", async t => {
  const { page, state, item } = await setup(t, run("PARTIAL_FAILED"));
  await localTiles(page);
  await page.setViewportSize({ width: 360, height: 640 });
  const results = [
    { keyword_id: "a", text: "магазин", rank: 3, label: "Позиция 3" },
    { keyword_id: "b", text: "продуктовый магазин", rank: 4, label: "Позиция 4" },
    { keyword_id: "c", text: "магазин рядом", rank: 11, label: "Позиция 11" },
    { keyword_id: "d", text: "магазин в центре", rank: null, label: "Техническая ошибка" },
  ];
  const grid = branch(3, 101);
  const cells = grid.keyword_results[0].cells;
  grid.keyword_results = results.map(({ keyword_id, rank }) => ({
    keyword_id,
    cells: cells.map(cell => ({ ...cell, rank, state: rank === null ? "FAILED" : "MEASURED",
      outcome: rank === null ? null : "FOUND" })),
  }));
  state.grid = () => ({ ...state.header(), grids: [grid], skipped_location_ids: [],
    keywords: results.map(({ keyword_id, text }) => ({ keyword_id, text })) });

  await page.goto(direct(item));
  await button(page, "B2 · Позиция 3").tap();
  const card = page.locator(".point-card");
  const cardColors = await Promise.all(results.map(({ label }) =>
    card.getByText(label, { exact: true }).evaluate(node => getComputedStyle(node).backgroundColor)));
  for (const [index, { keyword_id, label }] of results.entries()) {
    await select(page, "Поисковая фраза").selectOption(keyword_id);
    const pin = button(page, "B2 · " + label);
    const pinBackground = await pin.evaluate(node => getComputedStyle(node).backgroundColor);
    assert.equal(cardColors[index], pinBackground, label);
  }
  assert.equal(await card.getByText("Позиция 4", { exact: true }).evaluate(node => getComputedStyle(node).color),
    "rgb(51, 38, 0)");
});

for (const size of [3, 5, 7]) {
  test(size + "x" + size + " grid joins shuffled cells, preserves selection and fits the mobile screen", async t => {
    const { page, state, item } = await setup(t, run("PARTIAL_FAILED"));
    const tiles = await localTiles(page, size === 7);
    await page.setViewportSize({ width: 360, height: 640 });
    const grids = [branch(size, 101), branch(size, 102)];
    state.branches = [{ id: 101, name: "Светофор", address: "г. Минск, улица Казинца, 6а", is_active: true }];
    state.grid = () => ({ ...state.header(), grids, skipped_location_ids: [],
      keywords: [{ keyword_id: "a", text: "рядом" }, { keyword_id: "b", text: size === 7 ? "я".repeat(200) : "продуктовый магазин" }] });
    const summary = state.summary();
    state.summary = () => ({ ...summary, failed_checks: 2, data_quality_excluded: 1 });
    await page.goto(direct(item));
    const label = "Светофор — г. Минск, улица Казинца, 6а";
    await page.locator(".current-branch").filter({ hasText: label }).waitFor();
    assert.equal(await select(page, "Филиал").locator(":checked").innerText(), label);
    await page.locator(".pin.chosen").waitFor();
    assert.equal(await page.locator(".pin").count(), size ** 2);
    if (size === 3) {
      const legend = page.locator(".legend");
      for (const [rank, range, background] of [
        [3, "1–3", "rgb(22, 117, 59)"],
        [4, "4–10", "rgb(250, 204, 21)"],
        [10, "4–10", "rgb(250, 204, 21)"],
        [11, "11+", "rgb(187, 38, 43)"],
      ]) {
        const pin = page.getByRole("button", { name: new RegExp(` · Позиция ${rank}$`) });
        const swatch = legend.getByText(range, { exact: true }).locator("b");
        assert.equal(await pin.evaluate(node => getComputedStyle(node).backgroundColor), background, `Rank ${rank}`);
        assert.equal(await swatch.evaluate(node => getComputedStyle(node).backgroundColor), background, range);
      }
      const yellow = button(page, "B3 · Позиция 4");
      assert.equal(await yellow.evaluate(node => getComputedStyle(node).color), "rgb(51, 38, 0)");
      const error = button(page, "B1 · Техническая ошибка");
      assert.equal(await error.evaluate(node => getComputedStyle(node).backgroundColor), "rgb(51, 65, 85)");
      assert.equal(await legend.getByText("!", { exact: true }).evaluate(node => getComputedStyle(node).backgroundColor),
        "rgb(51, 65, 85)");
    }
    const center = ["B2", "C3", "D4"][(size - 3) / 2];
    assert.match(await page.locator(".chosen").innerText(), new RegExp(center));
    const map = page.locator(".grid-map");
    await map.scrollIntoViewIfNeeded();
    assert.ok(await map.evaluate(node => {
      const area = node.getBoundingClientRect();
      return [...node.querySelectorAll(".pin")].every(pin => {
        const rect = pin.getBoundingClientRect();
        return rect.left >= area.left && rect.right <= area.right && rect.top >= area.top && rect.bottom <= area.bottom;
      });
    }));
    if (size === 7) await page.getByText(/Не удалось загрузить подложку/).waitFor();
    else await page.locator(".leaflet-tile-loaded").first().waitFor();
    assert.ok(tiles.length);
    for (const tile of tiles) {
      assert.match(tile.url, /^https:\/\/tile\.openstreetmap\.org\/\d+\/\d+\/\d+\.png$/);
      assert.equal(tile.referer, new URL(page.url()).origin + "/");
    }
    const rows = page.locator("tbody tr");
    if (size === 3) assert.deepEqual(await rows.first().locator("td").allTextContents(), ["6", "33,33 %", "66,67 %", "66,67 %"]);
    assert.deepEqual(await rows.last().locator("td").allTextContents(), ["—", "—", "—", "0 %"]);
    assert.ok(await page.locator(".table-scroll").evaluate(el => el.scrollWidth > el.clientWidth));
    const card = page.locator(".point-card");
    await button(page, "A1 · Вне проверенного топа").tap();
    await card.getByText("Точка A1").waitFor();
    assert.match(await card.innerText(), /55\.80000, 37\.60000/);
    const values = card.locator(".point-values");
    assert.ok(await values.evaluate(list => list.scrollWidth <= list.clientWidth));
    for (const result of await values.locator("b").all()) {
      assert.ok(await result.evaluate(label => {
        const phrase = document.createRange();
        phrase.selectNodeContents(label.parentElement.firstChild);
        const text = phrase.getBoundingClientRect();
        const value = label.getBoundingClientRect();
        return value.top >= text.bottom && Math.abs(value.left - text.left) < 1;
      }), "Each result should start below its phrase at the same left edge");
    }
    await page.waitForFunction(() => {
      const area = document.querySelector(".grid-map").getBoundingClientRect();
      const popup = document.querySelector(".leaflet-popup")?.getBoundingClientRect();
      const credit = document.querySelector(".leaflet-control-attribution").getBoundingClientRect();
      return popup && popup.left >= area.left && popup.right <= area.right && popup.top >= area.top
        && popup.bottom <= credit.top && credit.right <= area.right && credit.bottom <= area.bottom;
    });
    await page.getByRole("link", { name: "OpenStreetMap contributors" }).waitFor();
    await button(page, "A2 · Недостаточно данных").press("Enter");
    await card.getByText("Точка A2").waitFor();
    await button(page, "A3 · Несколько совпадений").press("Space");
    await card.getByText("Точка A3").waitFor();
    await button(page, "Вся сетка").click();
    const error = size === 3 ? "B1" : "A4";
    await button(page, error + " · Техническая ошибка").click();
    await card.getByText("Техническая ошибка").waitFor();
    await page.waitForFunction(() => !document.querySelector(".leaflet-pan-anim"));
    const transform = () => page.locator(".leaflet-map-pane").evaluate(el => el.style.transform);
    const before = await transform();
    await rows.last().locator("td").first().click();
    assert.equal(await select(page, "Поисковая фраза").inputValue(), "b");
    assert.equal(await transform(), before);
    assert.match(await page.locator(".chosen").innerText(), new RegExp(error));
    await card.getByText("Точка " + error).waitFor();
    await select(page, "Филиал").selectOption("102");
    await page.locator(".chosen").waitFor();
    assert.match(await page.locator(".chosen").innerText(), new RegExp(center));
    assert.equal(await select(page, "Филиал").locator(":checked").innerText(), "Филиал №102");
    assert.equal(await card.count(), 0);
    await select(page, "Поисковая фраза").selectOption("a");
    assert.equal(await button(page, "рядом").getAttribute("aria-pressed"), "true");
    assert.equal(await mobileWidth(page), 360);
    assert.equal(state.reports.filter(part => part === "grid").length, 1);
  });
}
