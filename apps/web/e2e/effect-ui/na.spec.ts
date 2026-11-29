import { expect, test } from "@playwright/test";

/**
 * Contract tests for routes that intentionally have no Effect UI page: the
 * React route is a redirect or a 404, or it is an Electron-only window.
 * These are excluded from the verified-route score with a reason.
 */
test.describe("effect ui non-page routes", () => {
  test("/settings redirects to the verified account section", async ({
    page,
  }) => {
    await page.goto("/settings?effect=1");
    await expect(page).toHaveURL(/\/settings\/account$/);
  });

  test("/redirect lands on the chat route", async ({ page }) => {
    await page.goto("/redirect?effect=1");
    await expect(page).toHaveURL(/\/c$/);
  });

  test("/calendar and /setup are 404 pages", async ({ page }) => {
    for (const path of ["/calendar", "/setup"]) {
      await page.goto(`${path}?effect=1`);
      await expect(page.getByText("404", { exact: true })).toBeVisible();
      await expect(page.getByText("Page Not Found")).toBeVisible();
    }
  });
});
