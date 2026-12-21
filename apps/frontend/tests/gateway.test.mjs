import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";
import { baseURL } from "./gateway-url.mjs";
import { localTiles, mobileWidth } from "./tiles.mjs";

let browser;

before(async () => {
  browser = await chromium.launch({ channel: "chrome" });
});
after(async () => browser?.close());

async function open(t, path = "/") {
  const context = await browser.newContext({ baseURL });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(15000);
  await page.goto(path);
  await page.getByLabel("Логин").waitFor();
  return page;
}

async function login(page, username, password) {
  assert.ok(password, "Set DEMO_OWNER_PASSWORD and DEMO_VIEWER_PASSWORD for seed_demo");
  await page.getByLabel("Логин").fill(username);
  await page.getByLabel("Пароль").fill(password);
  await page.getByRole("button", { name: "Войти" }).click();
}

test("gateway separates Django, UI, missing assets and private routes", async t => {
  const page = await open(t);
  assert.equal(page.url(), baseURL + "/monitoring/");
  for (const [path, status] of [
    ["/admin/", 200], ["/static/admin/css/base.css", 200],
    ["/health/live", 200], ["/health/ready", 200],
    ["/api/v1/companies", 403], ["/api/v1/unknown", 404],
    ["/assets/missing.js", 404], ["/internal/v1/whoami", 404], ["/docs", 404],
  ]) {
    const response = await page.request.get(path);
    assert.equal(response.status(), status, path);
    assert.doesNotMatch(await response.text(), /id="root"/);
  }
  const unauthorized = await page.request.post("/api/v1/auth/login", { data: {} });
  assert.equal(unauthorized.status(), 403);
  const redirect = await page.request.get("/api-auth/login/?next=%2Fmonitoring%2F");
  assert.equal(redirect.status(), 200);
  assert.ok((await redirect.text()).includes('value="/monitoring/"'));
});

test("owner can retry after invalid password, restore session and log out", async t => {
  const page = await open(t);
  await login(page, "demo-owner", randomUUID());
  await page.getByText("Неверный логин или пароль.").waitFor();
  await login(page, "demo-owner", process.env.DEMO_OWNER_PASSWORD);
  const demo = page.getByRole("link", { name: "Coffee Demo" });
  await demo.or(page.getByRole("heading", { name: "Coffee Demo" })).waitFor();
  if (await demo.isVisible()) await demo.click();
  const company = page.getByRole("heading", { name: "Coffee Demo" });
  await company.waitFor();
  await page.reload();
  await company.waitFor();
  await page.getByRole("button", { name: "Выйти" }).click();
  await page.getByLabel("Логин").waitFor();
  assert.equal((await page.request.get("/api/v1/companies")).status(), 403);
});

test("viewer can exit without access to the owner screen on mobile", async t => {
  const page = await open(t, "/monitoring/?company_id=1");
  await page.setViewportSize({ width: 360, height: 640 });
  await login(page, "demo-viewer", process.env.DEMO_VIEWER_PASSWORD);
  await page.getByText("Для мониторинга нужны права владельца").waitFor();
  assert.equal(await page.getByText("Coffee Demo").count(), 0);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
  await page.getByRole("button", { name: "Выйти" }).click();
  await page.getByLabel("Логин").waitFor();
});

test("direct link cannot select a viewer company, even with one owned company", async t => {
  const page = await open(t);
  const requests = [];
  page.on("request", request => requests.push(new URL(request.url()).pathname));
  const companies = [
    { id: 1, name: "Owner A", is_owner: true },
    { id: 2, name: "Viewer B", is_owner: false },
    { id: 3, name: "Unknown" },
  ];
  await page.route("**/api/v1/companies", route => route.fulfill({ json: companies }));
  await page.goto("/monitoring/report?company_id=2");
  await page.getByText("Компания недоступна").waitFor();
  assert.equal(requests.some(path => path.startsWith("/api/v1/companies/")), false);
  companies.push({ id: 4, name: "Owner C", is_owner: true });
  await page.getByText("К моим компаниям").click();
  await page.getByText("Выберите компанию").waitFor();
  assert.equal(await page.getByRole("link").count(), 2);
  await page.getByText("Owner C").click();
  await page.getByRole("heading", { name: "Owner C" }).waitFor();
});

test("a failed company request can be retried without resubmitting credentials", async t => {
  const page = await open(t);
  await page.route("**/api/v1/companies", route => route.fulfill({ status: 502 }), { times: 1 });
  await page.reload();
  await page.getByText("Не удалось загрузить компании.").waitFor();
  await page.getByRole("button", { name: "Повторить" }).click();
  await page.getByLabel("Логин").waitFor();
});

test("fresh Coffee Demo handles concurrent edits, a lost receipt and a historical grid", {
  skip: process.env.TEST_FRESH_TRACKER !== "1",
}, async t => {
  const page = await open(t);
  await page.setViewportSize({ width: 360, height: 640 });
  const tiles = await localTiles(page);
  let gridReads = 0;
  page.on("request", request => { if (request.url().endsWith("/grid")) gridReads++; });
  assert.equal(await mobileWidth(page), 360);
  const button = (tab, name) => tab.getByRole("button", { name, exact: true });
  await login(page, "demo-owner", process.env.DEMO_OWNER_PASSWORD);
  const demo = page.getByRole("link", { name: "Coffee Demo" });
  await demo.or(page.getByRole("heading", { name: "Coffee Demo" })).waitFor();
  if (await demo.isVisible()) await demo.click();
  await page.getByText("Пока нет запусков.").waitFor();
  await button(page, "Создать проект").click();
  await page.getByRole("dialog").waitFor();
  assert.equal(await mobileWidth(page), 360);
  await page.getByLabel("Поисковые фразы").fill("кофейня рядом");
  await button(page, "Сохранить").click();
  await page.getByText("Настройки проекта сохранены.").waitFor();

  const other = await page.context().newPage();
  other.setDefaultTimeout(15000);
  await other.goto(baseURL + "/monitoring/");
  await button(other, "Настройки проекта").click();
  const draft = other.getByLabel("Поисковые фразы");
  await draft.fill("черновик");
  await button(page, "Настройки проекта").click();
  const phrases = "кофейня рядом\nкофе с собой";
  await page.getByLabel("Поисковые фразы").fill(phrases);
  await button(page, "Сохранить").click();
  await page.getByText(/Фраз в проекте — 2/).waitFor();
  await button(other, "Сохранить").click();
  await other.getByText(/Проект изменён/).waitFor();
  assert.equal(await draft.inputValue(), "черновик");
  await button(other, "Открыть актуальную версию").click();
  await button(other, "Сохранить").waitFor();
  assert.deepEqual((await draft.inputValue()).split("\n").sort(), phrases.split("\n").sort());
  await other.close();

  await page.reload();
  await page.setViewportSize({ width: 360, height: 480 });
  await page.getByText("Пока нет запусков.").waitFor();
  await button(page, "Новый запуск").click();
  await page.getByText("Ожидается проверок 150").waitFor();
  assert.equal(await mobileWidth(page), 360);
  assert.ok(await page.getByRole("dialog").evaluate(node => node.scrollHeight > node.clientHeight));
  let firstId;
  await page.route("**/tracking-runs", async route => {
    const response = await route.fetch();
    assert.equal(response.status(), 202);
    firstId = (await response.json()).runs[0].run_id;
    await route.abort("timedout");
  }, { times: 1 });
  await button(page, "Запустить замер").click();
  await button(page, "Повторить отправку").click();
  await page.getByText("Запуск принят.", { exact: true }).waitFor();
  await page.getByRole("listitem").waitFor();
  assert.equal(await page.getByRole("listitem").count(), 1);
  assert.equal((await page.getByRole("listitem").innerText()).includes(firstId), false);
  await page.getByRole("listitem").getByText("Сетка 5 × 5 · Радиус 2 км").waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);

  await page.getByRole("combobox", { name: "Каталог" }).selectOption("fake_maps");
  await page.getByRole("combobox", { name: "Статус" }).selectOption("COMPLETED");
  await page.setViewportSize({ width: 360, height: 640 });
  const completed = page.getByRole("listitem").filter({ hasText: "кофе с собой" });
  const deadline = Date.now() + 150000;
  while (Date.now() < deadline) {
    await completed.or(page.getByText("Нет запусков с такими фильтрами.")).waitFor();
    if (await completed.isVisible()) break;
    await page.waitForTimeout(3000);
    await button(page, "Обновить").click();
  }
  await button(page, "Открыть").click();
  await page.getByText("Итоги запуска").waitFor();
  assert.deepEqual(await page.locator("dd").allTextContents(), [
    "147 / 150", "98 %", "5,0138", "2,04 %", "97,96 %",
  ]);
  assert.equal(new URL(page.url()).searchParams.get("run_id"), firstId);
  const metrics = await page.locator("dd").allTextContents();
  const branch = page.getByRole("combobox", { name: "Филиал", exact: true });
  const phrase = page.getByRole("combobox", { name: "Поисковая фраза", exact: true });
  async function checkGrid() {
    await branch.selectOption({ label: "Coffee Demo 101" });
    await phrase.selectOption({ label: "кофейня рядом" });
    await button(page, "C3 · Позиция 2").click();
    const card = page.locator(".point-card");
    await card.getByText("Позиция 2", { exact: true }).waitFor();
    await card.getByText("Позиция 11", { exact: true }).waitFor();
    assert.equal(await page.locator(".pin").count(), 25);
    assert.equal(await page.locator("tbody tr").count(), 2);
    assert.equal(await mobileWidth(page), 360);
    assert.ok(tiles.length);
    if (gridReads === 1) {
      await page.screenshot({ fullPage: true, path: fileURLToPath(new URL("../../../test-results/ui4-coffee-mobile.png", import.meta.url)) });
    }
    await button(page, "кофе с собой").click();
    await button(page, "C3 · Позиция 11").waitFor();
    assert.equal(await phrase.locator(":checked").innerText(), "кофе с собой");
    assert.deepEqual(await page.locator("dd").allTextContents(), metrics);
  }
  await checkGrid();
  assert.equal(gridReads, 1);
  await page.reload();
  await page.getByText("147 / 150").waitFor();
  await page.goBack();
  await completed.waitFor();
  assert.equal(await page.getByRole("combobox", { name: "Статус" }).inputValue(), "COMPLETED");
  await button(page, "Настройки проекта").click();
  await page.getByLabel("Поисковые фразы").fill("новая фраза");
  await page.getByLabel("Сетка").selectOption("3");
  await button(page, "Сохранить").click();
  await page.getByText(/Фраз в проекте — 1 · Сетка 3 × 3/).waitFor();
  await button(page, "Открыть").click();
  await checkGrid();
  assert.equal(gridReads, 2);
  await page.setViewportSize({ width: 1440, height: 900 });
  await button(page, "Вся сетка").click();
  await button(page, "C3 · Позиция 11").click();
  await page.locator(".point-card").waitFor();
  await page.screenshot({ fullPage: true, path: fileURLToPath(new URL("../../../test-results/ui4-coffee.png", import.meta.url)) });
});
