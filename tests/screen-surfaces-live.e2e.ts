import type { BrowserTab } from "@e2e-dev/web";
import { expect } from "e2e";
import { test } from "./support/fixtures";
import { API_BASE_URL, SIM_ENABLED, type View } from "./support/harness";
import {
  answerInEach,
  askBefore,
  SCREEN_TURN_MS,
  screenChatTurn,
  screenMarker,
  seedInAppNotification,
} from "./support/screen-fixtures";
import { captureErrors, pageErrors } from "./support/screen-timeline";

/**
 * Live-push screen surfaces (batch sync, multi-tab notifications, todo workflow
 * generation) split into their own file so web-e2e-screen shards balance evenly.
 */

/** The unread count beside the header's notification bell. */
async function unreadBadge(view: View, tab?: BrowserTab): Promise<number> {
  if (tab) await tab.activate();
  return view.browser.evaluate(() => {
    const bell = document.querySelector('[aria-label="Notifications"]');
    return Number(bell?.textContent?.replace(/\D/g, "") || 0);
  });
}

test.describe("screen surfaces live push", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 4 * SCREEN_TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  // Every load used to log "Maximum update depth exceeded" once ~26 cached conversations synced at once.
  test("a page load that syncs many changed conversations lists them without a render loop", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const ids = Array.from({ length: 30 }, () => crypto.randomUUID());
    await answerInEach(account, ids, screenMarker("cached"));
    const syncs: number[] = [];
    await browser.route(/\/conversations\/batch-sync$/, async (route) => {
      const response = await route.fetch();
      syncs.push(response.status);
      await route.fulfill({
        status: response.status,
        headers: response.headers,
        body: await response.body(),
      });
    });
    const newest = browser
      .locator(`a[href$="/c/${ids[ids.length - 1]}"]`)
      .first();
    await app.open("/c");
    await expect(newest, "the conversations are listed").toBeVisible({
      timeout: SCREEN_TURN_MS,
    });
    // Each conversation changes while the page is away; the next load syncs all of them.
    await app.open(new URL(API_BASE_URL).origin);
    await answerInEach(account, ids, screenMarker("changed"));
    await captureErrors(view);
    const syncsBefore = syncs.length;
    await app.open("/c");
    await expect(newest).toBeVisible({ timeout: SCREEN_TURN_MS });
    await expect
      .poll(() => syncs.length, { timeout: SCREEN_TURN_MS })
      .toBeGreaterThan(syncsBefore);
    // Let the sync land in the store before reading the console.
    await new Promise((resolve) => setTimeout(resolve, 5_000));
    expect(
      syncs.filter((status) => status !== 200),
      "every sync answered",
    ).toEqual([]);
    const errors = await pageErrors(view);
    expect(
      errors.filter((error) => /Maximum update depth/.test(error)),
      "no render loop on load",
    ).toEqual([]);
  });

  test("reading a notification in one tab clears it in the other", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await seedInAppNotification(account, screenMarker("notify"));
    await app.open("/c");
    const firstTab = browser.tabs()[0];
    const secondTab = await browser.newTab();
    await app.open("/c");
    await expect
      .poll(() => unreadBadge(view, firstTab), { timeout: SCREEN_TURN_MS })
      .toBeGreaterThan(0);
    await expect
      .poll(() => unreadBadge(view, secondTab), { timeout: SCREEN_TURN_MS })
      .toBeGreaterThan(0);

    await firstTab.activate();
    await screen
      .getByRole("button", { name: "Notifications", exact: false })
      .click();
    await screen
      .getByRole("button", { name: "Mark all as read", exact: false })
      .click();
    await expect
      .poll(() => unreadBadge(view, firstTab), { timeout: SCREEN_TURN_MS })
      .toBe(0);
    await expect
      .poll(() => unreadBadge(view, secondTab), {
        timeout: SCREEN_TURN_MS,
        message: "the other tab clears live",
      })
      .toBe(0);
  });

  test("a todo created in chat shows its workflow generation outcome live", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const title = screenMarker("wf");
    await screenChatTurn(
      view,
      `[[tool:create_todo {"title":"${title}"}]] [[say:Todo made.]]`,
      "Todo made.",
    );
    await app.open("/todos");
    await screen
      .getByRole("button", { name: `Open todo ${title}`, exact: false })
      .click();
    await expect(
      screen.getByRole("heading", {
        level: 1,
        name: title,
        exact: false,
      }),
    ).toBeVisible({
      timeout: SCREEN_TURN_MS,
    });
    await expect(
      screen.getByText("Suggested Workflow", { exact: false }),
    ).toBeVisible({
      timeout: SCREEN_TURN_MS,
    });
    await screen
      .getByRole("button", { name: "Generate Workflow", exact: false })
      .click();
    await expect(
      screen.getByText("Generating...", { exact: false }),
    ).toBeVisible({
      timeout: SCREEN_TURN_MS,
    });
    // The scripted model cannot write a GeneratedWorkflow, so generation ends failed
    // under sim; what this pins is that the worker's outcome reaches the open page live.
    await expect(
      screen
        .getByRole("button", { name: "Regenerate", exact: true })
        .or(screen.getByText("That didn't work", { exact: false })),
      "the generation outcome is pushed to the open todo",
    ).toBeVisible({ timeout: SCREEN_TURN_MS });
    await expect(
      screen.getByText("Generating...", { exact: false }),
    ).toHaveCount(0);
  });
});
