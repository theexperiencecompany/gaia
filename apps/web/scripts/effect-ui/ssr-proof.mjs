/**
 * Proves `/todos?effect=1` is server-rendered and hydrates in the Next host:
 *
 *   1. The response HTML carries the todo rows, not the loading view, and the
 *      same request without `?effect=1` does not. Next streams the route
 *      shell first, so the script reports the row's byte offset rather than
 *      pretending the first chunk is the page.
 *   2. The HTML was rendered for the cookie's user, so SSR forwarded auth.
 *   3. The client emits no second initial list fetch; the server's state is
 *      adopted.
 *   4. React reports no hydration warning and the root is interactive.
 *
 * Usage (dev stack up on web 3740 and API 8740):
 *   cd apps/web && node scripts/effect-ui/ssr-proof.mjs
 *
 * Env: WEB_PORT, API_PORT, SSR_PROOF_USER (default ssr-proof@gaia.local).
 * The script mints that user, seeds one todo, and deletes it on exit.
 */
import assert from "node:assert/strict";
import { chromium } from "@playwright/test";

const WEB = `http://localhost:${process.env.WEB_PORT ?? "3740"}`;
const API = `http://localhost:${process.env.API_PORT ?? "8740"}/api/v1`;
const USER =
  process.env.SSR_PROOF_USER ??
  `ssr-proof-${Date.now()}-${process.pid}@gaia.local`;
const COOKIE = `dev_bypass_user=${USER}`;
const TITLE = `SSR proof ${Date.now()}`;
const results = [];

const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"}  ${name}${detail === "" ? "" : ` — ${detail}`}`);
};

const json = (path, init = {}) =>
  fetch(`${API}${path}`, {
    ...init,
    headers: {
      "content-type": "application/json",
      ...(init.headers ?? {}),
    },
  });

const assertOk = async (response, label) => {
  if (!response.ok) {
    assert.fail(`${label}: ${response.status} ${await response.text()}`);
  }
};

const seed = async () => {
  await json(`/dev/users/${encodeURIComponent(USER)}`, {
    method: "DELETE",
  }).catch(() => undefined);

  const minted = await json("/dev/users", {
    method: "POST",
    body: JSON.stringify({ email: USER, name: "SSR Proof" }),
  });
  await assertOk(minted, "mint");

  const seeded = await json("/dev/seed", {
    method: "POST",
    body: JSON.stringify({ email: USER, todos: 0, conversations: 0, pro: true }),
  });
  await assertOk(seeded, "seed");

  const created = await json("/todos", {
    method: "POST",
    headers: { cookie: COOKIE },
    body: JSON.stringify({ title: TITLE, priority: "none" }),
  });
  await assertOk(created, "todo seed");
  return (await created.json()).id;
};

const readBody = async (path, headers = {}) => {
  const started = Date.now();
  const response = await fetch(`${WEB}${path}`, { headers });
  const body = await response.text();
  return { status: response.status, body, elapsed: Date.now() - started };
};

const HYDRA_WARNING = /hydrat|did not match|server-rendered html|server rendered html/i;

let todoId;
let browser;
try {
  todoId = await seed();

  // Warm the dev compiler so the measured request is the render, not a cold
  // Turbopack build.
  await fetch(`${WEB}/todos?effect=1`, { headers: { cookie: COOKIE } }).then((r) =>
    r.text(),
  );

  const body = await readBody("/todos?effect=1", { cookie: COOKIE });
  const rowOffset = body.body.indexOf("data-row-id=");
  check("SSR responds 200", body.status === 200, `${body.elapsed}ms`);
  check(
    "server HTML has todo rows",
    rowOffset !== -1,
    rowOffset === -1
      ? "no rows"
      : `first row at byte ${rowOffset} of ${body.body.length}`,
  );
  check(
    "server HTML is not the loading view",
    !body.body.includes("Loading tasks"),
  );
  check("server HTML has the cookie user's todo", body.body.includes(TITLE));
  check(
    "server HTML carries the query state",
    body.body.includes("Todos/ListTodos") && body.body.includes("~query"),
  );

  const other = await readBody("/todos?effect=1");
  check(
    "a different cookie renders different rows",
    !other.body.includes(TITLE),
    "default dev user does not own the seeded todo",
  );

  const react = await readBody("/todos");
  check(
    "the React fallback stays client-only",
    !react.body.includes("data-row-id="),
    "no Effect markup without ?effect=1",
  );

  browser = await chromium.launch();
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
  });
  await context.addCookies([
    { name: "dev_bypass_user", value: USER, domain: "localhost", path: "/" },
  ]);
  const page = await context.newPage();
  const started = Date.now();

  const messages = [];
  page.on("console", (message) => {
    if (message.type() === "warning" || message.type() === "error") {
      messages.push(message.text());
    }
  });
  page.on("pageerror", (error) => messages.push(`pageerror: ${error.message}`));

  const listRequests = [];
  page.on("request", (request) => {
    const url = request.url();
    if (!url.includes("/api/v1/todos?")) return;
    // The React shell sends x-timezone; the Effect Api sends only content-type.
      if (request.headers()["x-timezone"] === undefined) {
      listRequests.push(`${Date.now() - started}ms ${url} ${JSON.stringify(request.headers()["content-type"] ?? "")}`);
    }
  });

  await page.goto(`${WEB}/todos?effect=1`, {
    waitUntil: "domcontentloaded",
    timeout: 120_000,
  });
  await page.locator("[data-row-id]").first().waitFor({ timeout: 60_000 });
  check(
    "hydrated DOM has the seeded row",
    (await page.getByText(TITLE, { exact: true }).count()) > 0,
  );

  // StrictMode's second hydration, any adoption mismatch, and a stale-state
  // refetch would all land inside this window.
  await page.waitForTimeout(6_000);

  const rowIds = await page
    .locator("[data-row-id]")
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute("data-row-id")));
  check("no duplicate row markup", new Set(rowIds).size === rowIds.length, `${rowIds.length} rows`);

  const hydrationWarnings = messages.filter((message) => HYDRA_WARNING.test(message));
  check(
    "0 hydration warnings",
    hydrationWarnings.length === 0,
    hydrationWarnings[0]?.slice(0, 200) ?? "",
  );

  check(
    "no client refetch of the server's list",
    listRequests.length === 0,
    listRequests.join(", "),
  );

  const headerText = await page
    .getByText(/^\d+ tasks?$/)
    .first()
    .textContent()
    .catch(() => null);
  check("header count matches the hydrated list", headerText === "1 task", String(headerText));

  const puts = [];
  page.on("request", (request) => {
    if (request.method() === "PUT" && request.url().includes("/api/v1/todos/")) {
      puts.push(request.url());
    }
  });
  const box = page.locator("[data-row-id] input[type=checkbox]").first();
  await box.click({ force: true });
  await page.waitForTimeout(1_500);
  check("hydration attached the row's handler", puts.length === 1, `${puts.length} PUT`);
} finally {
  if (browser !== undefined) await browser.close();
  if (todoId !== undefined) {
    await json(`/todos/${encodeURIComponent(todoId)}`, {
      method: "DELETE",
      headers: { cookie: COOKIE },
    }).catch(() => undefined);
  }
  await json(`/dev/users/${encodeURIComponent(USER)}`, { method: "DELETE" }).catch(
    () => undefined,
  );
}

const failed = results.filter((result) => !result.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length === 0 ? 0 : 1);
