import { test } from "@e2e-dev/web";
import { expect } from "e2e";

const COMPOSER = "What can I do for you today?";
// /calendar is intentionally disabled in the app (it calls notFound()) until
// the calendar ships; it returns here when the page does.
const MAIN_ROUTES = [
  "/todos",
  "/workflows",
  "/integrations",
  "/settings",
] as const;

/**
 * The dev-stack contract: the bypass authenticates us and onboarding does not
 * bounce us. Locator checks only, so this file is the CI gate.
 */
test.describe("app shell", () => {
  test("the chat composer opens inside the authenticated app", async ({
    app,
    browser,
    screen,
  }) => {
    await app.open("/c");

    await expect(browser).toHaveURL(/\/c(\/|$|\?)/);
    await expect(
      screen.getByPlaceholder(COMPOSER, { exact: false }),
    ).toBeVisible();
  });

  test("the composer stays usable on a phone viewport", async ({
    app,
    browser,
    screen,
  }) => {
    await browser.setViewport({ width: 390, height: 844 });
    await app.open("/c");

    await expect(
      screen.getByPlaceholder(COMPOSER, { exact: false }),
    ).toBeVisible();
  });

  for (const route of MAIN_ROUTES) {
    test(`${route} renders instead of redirecting`, async ({
      app,
      browser,
    }) => {
      // e2e has no page.goto response, so arm the wait before navigating.
      // A 404 is below 400 but means the page is gone, so it fails too.
      const response = browser.waitForResponse({ method: "GET", url: route });
      await app.open(route);

      await expect(browser).toHaveURL(new RegExp(`${route}(\\?|#|$|/)`));
      const status = (await response).status;
      expect(status).toBeLessThan(400);
      expect(status).not.toBe(404);
    });
  }
});
