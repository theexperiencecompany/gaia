import { expect } from "e2e";
import { test } from "../support/fixtures";
import { SIM_ENABLED, sendMessage, type View } from "../support/harness";
import { askBefore } from "../support/screen-fixtures";

const TURN_MS = 90_000;
const CONVERSATION_URL = /\/c\/[0-9a-f-]{36}/;

/** A to-do made in chat is the same record the Tasks page opens and ticks. */
test.describe("cross-surface", {
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 3 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  test("a to-do created in chat is on the Tasks page and can be ticked there", async ({
    app,
    browser,
    screen,
  }) => {
    const view: View = { app, browser, screen };
    const title = `cross-surface ${Date.now().toString(36)}`;

    await app.open("/c");
    await sendMessage(
      view,
      `[[tool:create_tasks {"tasks":[{"title":"${title}","who":"user"}]}]] [[say:To-do made.]]`,
    );
    await expect(browser).toHaveURL(CONVERSATION_URL, { timeout: TURN_MS });
    await screen
      // Exact: the sent message holds these words too, inside its script.
      .getByText("To-do made.")
      .waitFor({ timeout: TURN_MS });

    await app.open("/tasks");
    await screen
      .getByRole("button", `Open ${title}`)
      .waitFor({ timeout: TURN_MS });
    await screen.getByRole("checkbox", `Complete ${title}`).tap();
    await expect(screen.getByRole("checkbox", `Reopen ${title}`)).toBeVisible();
  });
});
