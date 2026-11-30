#!/usr/bin/env node
/**
 * Drives the Effect UI `/login` and `/signup` pages against the fixture API in
 * a real browser, so the painted form is proven to submit, fail, validate and
 * navigate rather than only render.
 *
 *   bash scripts/effect-ui/fixture-stack.sh --detach
 *   node scripts/effect-ui/verify-auth-flow.mjs
 *
 * Each check prints `ok` or `FAIL` and the process exits 1 on any failure. The
 * fixture API accepts exactly `FIXTURE_EMAIL`/`FIXTURE_PASSWORD`; `@closed.test`
 * answers `registration_closed`, and `?invite=expired` answers `invite_invalid`.
 */
import { chromium } from "@playwright/test";
import {
  FIXTURE_EMAIL,
  FIXTURE_PASSWORD,
  FIXTURE_SESSION_COOKIE,
  FIXTURE_SESSION_TOKEN,
} from "./fixture-api.mjs";

const BASE_URL = `http://localhost:${process.env.FIXTURE_WEB_PORT ?? "4740"}`;
const RESET_COMMAND =
  "docker compose -p gaia-selfhost exec gaia-backend python -m app.scripts.reset_admin_password";
const MIN_PASSWORD_COPY = "Password must be at least 8 characters.";
const INVITE_INVALID_COPY =
  "This invite link was already used or has expired. Ask for a new one.";
const INVALID_CREDENTIALS_COPY = "Invalid email or password.";
const CLOSED_NOTICE =
  "Sign-ups here need an invite link. Ask the person who runs this GAIA.";

const results = [];
const check = (name, ok, detail = "") => {
  results.push({ name, ok, detail });
  console.log(`${ok ? "ok  " : "FAIL"} ${name}${detail === "" ? "" : `  (${detail})`}`);
};

const browser = await chromium.launch();

const openPage = async (path, { clipboard = false, delayAuthMs = 0 } = {}) => {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 900 },
    colorScheme: "dark",
  });
  if (clipboard) {
    await context.grantPermissions(["clipboard-read", "clipboard-write"], {
      origin: BASE_URL,
    });
  }
  const page = await context.newPage();
  const requests = [];
  await page.route("**/api/v1/auth/**", async (route) => {
    const request = route.request();
    if (request.method() === "OPTIONS") {
      await route.continue();
      return;
    }
    let body = null;
    try {
      body = request.postDataJSON();
    } catch {
      body = request.postData();
    }
    requests.push({ body, method: request.method(), path: new URL(request.url()).pathname.replace(/^\/api\/v1/, "") });
    if (delayAuthMs > 0) {
      await new Promise((resolve) => setTimeout(resolve, delayAuthMs));
    }
    await route.continue();
  });
  await page.goto(`${BASE_URL}${path}`, {
    waitUntil: "domcontentloaded",
    timeout: 90_000,
  });
  // The dev server's console-error overlay is a second `[role="dialog"]`; it
  // is not the page under test.
  await page
    .addStyleTag({ content: "nextjs-portal{display:none!important}" })
    .catch(() => {});
  await page
    .locator('input[autocomplete="email"]')
    .waitFor({ state: "visible", timeout: 60_000 });
  return { context, page, requests };
};

/** Answers the full-page navigation `window.location.assign` starts. */
const stubRedirect = (page, path) =>
  page.route(
    (url) => url.pathname === path,
    (route) =>
      route.fulfill({
        status: 200,
        contentType: "text/html",
        body: `<!doctype html><title>redirected</title><p>${path}</p>`,
      }),
  );

const fillLogin = async (page, { email = FIXTURE_EMAIL, password = FIXTURE_PASSWORD } = {}) => {
  await page.locator('input[autocomplete="email"]').fill(email);
  await page.locator('input[autocomplete="current-password"]').fill(password);
};

// ---------------------------------------------------------------------------
// Login
// ---------------------------------------------------------------------------

{
  const { context, page, requests } = await openPage("/login?effect=1");
  await stubRedirect(page, "/c");
  await fillLogin(page);
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL((url) => url.pathname === "/c", { timeout: 15_000 });

  const post = requests.find(
    (request) => request.path === "/auth/login" && request.method === "POST",
  );
  check(
    "login: posts the credentials to /api/v1/auth/login",
    post?.body?.email === FIXTURE_EMAIL &&
      post?.body?.password === FIXTURE_PASSWORD,
    JSON.stringify(post?.body),
  );
  const cookie = (await context.cookies()).find(
    (entry) => entry.name === FIXTURE_SESSION_COOKIE,
  );
  check(
    "login: the session cookie lands",
    cookie?.value === FIXTURE_SESSION_TOKEN,
    cookie?.value,
  );
  check("login: success navigates to /c", new URL(page.url()).pathname === "/c");
  await context.close();
}

{
  const { context, page, requests } = await openPage("/login?effect=1");
  await fillLogin(page, { password: "wrong-password" });
  await page.getByRole("button", { name: "Sign in" }).click();
  await page
    .locator('[role="alert"]')
    .filter({ hasText: INVALID_CREDENTIALS_COPY })
    .waitFor({ timeout: 15_000 });

  check("login: a 401 paints React's rejection copy", true);
  check("login: a failed sign-in stays on /login", new URL(page.url()).pathname === "/login");
  check(
    "login: a failed sign-in re-enables the fields",
    (await page.locator('input[autocomplete="email"]').isDisabled()) === false &&
      (await page.getByRole("button", { name: "Sign in" }).isDisabled()) === false,
  );
  check(
    "login: only one request was sent",
    requests.filter((request) => request.path === "/auth/login").length === 1,
  );
  await context.close();
}

{
  const { context, page, requests } = await openPage("/login?effect=1");
  await stubRedirect(page, "/c");
  await fillLogin(page);
  await page.locator('input[autocomplete="current-password"]').press("Enter");
  await page.waitForURL((url) => url.pathname === "/c", { timeout: 15_000 });
  check(
    "login: Enter in the password field submits",
    requests.some((request) => request.path === "/auth/login"),
  );
  await context.close();
}

{
  const { context, page } = await openPage("/login?effect=1");
  await page.getByRole("button", { name: "Show password" }).click();
  const revealed = await page
    .locator('input[autocomplete="current-password"]')
    .getAttribute("type");
  await page.getByRole("button", { name: "Hide password" }).click();
  const hidden = await page
    .locator('input[autocomplete="current-password"]')
    .getAttribute("type");
  check("login: the reveal toggle swaps the type", revealed === "text" && hidden === "password");
  await context.close();
}

{
  const { context, page, requests } = await openPage("/login?effect=1", {
    delayAuthMs: 600,
  });
  await stubRedirect(page, "/c");
  await fillLogin(page);
  // A fast double click: the first submit disables the button, so the browser
  // delivers no second click to it. The Model guard covers a submit that is
  // already in flight (see the AuthPages story test).
  const button = await page
    .getByRole("button", { name: "Sign in" })
    .boundingBox();
  await page.mouse.dblclick(button.x + button.width / 2, button.y + button.height / 2, {
    delay: 10,
  });
  await page.waitForTimeout(1_200);
  check(
    "login: a double click sends one request",
    requests.filter((request) => request.path === "/auth/login").length === 1,
    String(requests.length),
  );
  await context.close();
}

{
  const { context, page } = await openPage("/login?effect=1", { clipboard: true });
  await page.getByRole("button", { name: "Forgot password?" }).click();
  const dialog = page.getByRole("dialog", { name: "Reset admin password" });
  await dialog.waitFor({ timeout: 5_000 });
  check(
    "login modal: the reset command paints",
    (await dialog.textContent()).includes(RESET_COMMAND),
  );

  await page.getByRole("button", { name: "Copy to clipboard" }).click();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  check("login modal: copy writes the command", copied === RESET_COMMAND, copied);
  await page.getByRole("button", { name: "Copied" }).waitFor({ timeout: 5_000 });

  await page.keyboard.press("Escape");
  await dialog.waitFor({ state: "detached", timeout: 5_000 });
  check("login modal: Escape closes", (await dialog.count()) === 0);

  await page.getByRole("button", { name: "Forgot password?" }).click();
  await dialog.waitFor({ timeout: 5_000 });
  await page.mouse.click(8, 8);
  await dialog.waitFor({ state: "detached", timeout: 5_000 });
  check("login modal: the backdrop closes", (await dialog.count()) === 0);
  await context.close();
}

// ---------------------------------------------------------------------------
// Signup
// ---------------------------------------------------------------------------

{
  const { context, page, requests } = await openPage("/signup?effect=1");
  await stubRedirect(page, "/c");
  await page.locator('input[autocomplete="name"]').fill("  Ada Lovelace  ");
  await page.locator('input[autocomplete="email"]').fill(" ada@heygaia.io ");
  await page.locator('input[autocomplete="new-password"]').fill("correct-horse");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL((url) => url.pathname === "/c", { timeout: 15_000 });

  const post = requests.find((request) => request.path === "/auth/signup");
  check(
    "signup: posts the trimmed form to /api/v1/auth/signup",
    post?.method === "POST" &&
      post.body?.name === "Ada Lovelace" &&
      post.body?.email === "ada@heygaia.io" &&
      post.body?.password === "correct-horse",
    JSON.stringify(post?.body),
  );
  check("signup: a member lands on /c", new URL(page.url()).pathname === "/c");
  const cookie = (await context.cookies()).find(
    (entry) => entry.name === FIXTURE_SESSION_COOKIE,
  );
  check("signup: the session cookie lands", cookie?.value === FIXTURE_SESSION_TOKEN);
  await context.close();
}

{
  const { context, page, requests } = await openPage("/signup?effect=1&invite=invite-token");
  await stubRedirect(page, "/c");
  await page.locator('input[autocomplete="email"]').fill("ada@heygaia.io");
  await page.locator('input[autocomplete="new-password"]').fill("correct-horse");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.waitForURL((url) => url.pathname === "/c", { timeout: 15_000 });

  const post = requests.find((request) => request.path === "/auth/signup");
  check(
    "signup: the invite token rides in the body",
    post?.body?.invite === "invite-token",
    JSON.stringify(post?.body),
  );
  await context.close();
}

{
  const { context, page, requests } = await openPage("/signup?effect=1");
  await page.locator('input[autocomplete="email"]').fill("ada@heygaia.io");
  await page.locator('input[autocomplete="new-password"]').fill("short");
  await page.getByRole("button", { name: "Create account" }).click();
  await page
    .locator('[role="alert"]')
    .filter({ hasText: MIN_PASSWORD_COPY })
    .waitFor({ timeout: 5_000 });
  check("signup: a short password raises React's message", true);
  check(
    "signup: a short password never reaches the API",
    requests.filter((request) => request.path === "/auth/signup").length === 0,
  );
  await context.close();
}

{
  const { context, page } = await openPage("/signup?effect=1&invite=expired");
  await page.locator('input[autocomplete="email"]').fill("ada@heygaia.io");
  await page.locator('input[autocomplete="new-password"]').fill("correct-horse");
  await page.getByRole("button", { name: "Create account" }).click();
  await page
    .locator('[role="alert"]')
    .filter({ hasText: INVITE_INVALID_COPY })
    .waitFor({ timeout: 15_000 });
  check("signup: a spent invite paints the invite copy", true);
  await context.close();
}

{
  const { context, page } = await openPage("/signup?effect=1");
  await page.locator('input[autocomplete="email"]').fill("ada@closed.test");
  await page.locator('input[autocomplete="new-password"]').fill("correct-horse");
  await page.getByRole("button", { name: "Create account" }).click();
  await page
    .locator('[role="alert"]')
    .filter({ hasText: CLOSED_NOTICE })
    .waitFor({ timeout: 15_000 });
  check(
    "signup: registration_closed repaints the notice in place",
    (await page.locator("form").count()) === 0 &&
      (await page.getByRole("heading", { name: "Create your account" }).count()) === 1,
  );
  await context.close();
}

await browser.close();

const failed = results.filter((result) => !result.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
process.exit(failed.length === 0 ? 0 : 1);
