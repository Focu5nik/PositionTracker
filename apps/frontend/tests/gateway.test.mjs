import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { after, before, test } from "node:test";
import { chromium } from "playwright-core";

const port = Number(process.env.MONOLITH_PORT || 8000);
const baseURL = `http://127.0.0.1:${port}`;
let browser;

before(async () => {
  browser = await chromium.launch({ channel: "chrome" });
});
after(async () => browser?.close());

async function open(t, path = "/") {
  const page = await browser.newPage({ baseURL });
  t.after(() => page.context().close());
  page.setDefaultTimeout(7000);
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
