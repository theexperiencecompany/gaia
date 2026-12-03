import { test } from "@e2e-dev/web";
import { expect } from "e2e";

/**
 * The dev-stack contract: the bypass authenticates us and onboarding does not
 * bounce us. These checks never call a model, so they gate the harness itself.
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
      screen.getByPlaceholder("What can I do for you today?", {
        exact: false,
      }),
    ).toBeVisible();
  });

  test("every main route renders instead of redirecting", async ({
    app,
    browser,
  }) => {
    for (const route of [
      "/todos",
      "/calendar",
      "/workflows",
      "/integrations",
      "/settings",
    ]) {
      await app.open(route);
      await expect(browser).toHaveURL(new RegExp(`${route}(\\?|#|$|/)`));
    }
  });

  test("the composer stays usable on a phone viewport", async ({
    app,
    browser,
    screen,
  }) => {
    await browser.setViewport({ width: 390, height: 844 });
    await app.open("/c");

    await expect(
      screen.getByPlaceholder("What can I do for you today?", {
        exact: false,
      }),
    ).toBeVisible();
  });
});
