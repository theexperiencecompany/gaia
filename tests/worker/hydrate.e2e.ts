import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { breakage, watchForBreakage } from "../support/worker-page";

/**
 * The built worker's pages must hydrate, not only render: a client chunk that
 * throws or fails to load still ships a 200 with the right title.
 */
const CHAT_ROUTE = "/c/00000000-0000-0000-0000-000000000000";
const OAUTH_LOGIN = "/oauth/login/workos";

test("the (main) app shell hydrates", async ({ app, browser }) => {
  await watchForBreakage(browser, app.baseUrl);

  await app.open(CHAT_ROUTE);

  expect(await breakage(browser)).toEqual([]);
  await expect(browser.locator('[data-slot="sidebar-inset"]')).toBeVisible();
  await expect(browser.locator("#main-content")).toBeAttached();
  // With the API offline no user is ever read, so only the sidebar's placeholder may show.
  await expect(
    browser.locator('[data-keyboard-shortcut="create-chat"]'),
  ).toHaveCount(0);
});

test("the login page hydrates and hands off to the OAuth login", async ({
  app,
  browser,
}) => {
  await watchForBreakage(browser, app.baseUrl);
  // The handoff is a top-level navigation to the API. Answering it with a 204
  // keeps the login document alive, so its log can be read after the request;
  // the API itself stays offline.
  await browser.route(/\/oauth\/login\/workos(\?|$)/, (route) =>
    route.fulfill({ status: 204, body: "" }),
  );
  // The redirect is client code, so reaching the API proves the page hydrated.
  const handoff = browser.waitForRequest(
    (request) => new URL(request.url).pathname.endsWith(OAUTH_LOGIN),
    { timeout: 10_000 },
  );

  // e2e has no waitUntil: "commit". The handoff is a router.replace from a
  // hydration effect, so the navigation may be superseded before it reports
  // load; the request and the clean log are the assertions.
  await browser
    .goto("/login", { waitUntil: "domcontentloaded" })
    .catch(() => undefined);

  await handoff;
  expect(await breakage(browser)).toEqual([]);
});
