import { test } from "@e2e-dev/web";
import { OFFLINE } from "@gaia/shared/sign-in/refusals";
import { expect } from "e2e";
import { breakage, watchForBreakage } from "../support/worker-page";

/**
 * The built worker's pages must hydrate, not only render: a client chunk that
 * throws or fails to load still ships a 200 with the right title.
 */
const CHAT_ROUTE = "/c/00000000-0000-0000-0000-000000000000";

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

test("the login page takes over the card it was sent with", async ({
  app,
  browser,
  screen,
}) => {
  await watchForBreakage(browser, app.baseUrl);

  await app.open("/login");
  await expect(
    screen.getByRole("link", { name: "Continue with Google" }),
  ).toHaveAttribute("href", /\/oauth\/login\/workos\?provider=google$/);

  // The button is sent disabled, so an answer proves the script is listening.
  await screen.getByLabel("Your email").fill("someone@example.com");
  await screen.getByRole("button", { name: "Continue" }).tap();
  await expect(screen.getByText(OFFLINE)).toBeVisible();

  // Only a build that serves the animation and its player gets this far.
  await expect(browser.locator(".gaia-sign-in.is-alive")).toBeVisible();
  expect(await breakage(browser)).toEqual([]);
});
