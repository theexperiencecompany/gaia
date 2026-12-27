import { expect } from "e2e";
import { APPROVAL_COPY } from "../libs/shared/ts/src/chat/approvalCopy";
import { test } from "./support/fixtures";
import { SIM_ENABLED, type View } from "./support/harness";
import {
  askBefore,
  backdateApproval,
  conversationIdOf,
  runEnded,
} from "./support/screen-fixtures";
import {
  expectTodos,
  finish,
  HOLD_MS,
  openNewChat,
  SWEEP_MS,
  sendAndOpen,
  TURN_MS,
  todo,
} from "./support/screen-flows";
import {
  botLinesReading,
  currentScreen,
  expectReloadMatches,
  expectScreenOnlyGrew,
  recordScreen,
  settledScreen,
  stillScreen,
  toolSections,
} from "./support/screen-timeline";

/**
 * Approval card lifecycle invariants for the chat screen (split from
 * screen-over-time.e2e.ts so every CI shard runs multiple spec files across
 * parallel workers).
 */

test.describe("screen over time — approvals", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 5 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, ["create_todo"]));

  /** Ask to approve a todo; `before` scripts what the work does after the ask and before `reply`. */
  async function askForApproval(
    view: View,
    title: string,
    reply: string,
    before = "",
  ) {
    await openNewChat(view);
    await sendAndOpen(view, `${todo(title)} ${before}[[say:${reply}]]`);
    const card = view.screen
      .getByText(APPROVAL_COPY.needsApproval, { exact: false })
      .first();
    await expect(card).toBeVisible({ timeout: TURN_MS });
    await expectScreenOnlyGrew(view);
  }

  test("approving runs the call in the same work section", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await askForApproval(view, "ap-1", "Approved and added.");
    await screen.getByRole("button", { name: APPROVAL_COPY.approve }).click();
    const live = await finish(view, "Approved and added.");
    expect(
      toolSections(live),
      "the approved call joins its work, not a new section",
    ).toBe(1);
    expect(
      botLinesReading(live, APPROVAL_COPY.needsApproval),
      "the card resolved",
    ).toBe(0);
    await expectTodos(view, ["ap-1"]);
  });

  // Conversation 741603c7: Approve tapped while the run still wound down read "please approve" after.
  test("approving before the work's run ends is never followed by a stale ask", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const ask = "Approve fa-1 in the card.";
    const done = "Added fa-1.";
    const finishAsking = `[[tool:finish_task {"result":"${ask}","outcome":"ask"}]]`;
    // The run holds its last step, so the tap lands before it ends asking.
    await askForApproval(
      view,
      "fa-1",
      done,
      `[[wait:${HOLD_MS}]] ${finishAsking} `,
    );
    await screen.getByRole("button", { name: APPROVAL_COPY.approve }).click();
    const live = await finish(view, done);
    expect(botLinesReading(live, ask), "the decided ask is never said").toBe(0);
    expect(botLinesReading(live, done), "the work is reported once").toBe(1);
    expect(toolSections(live)).toBe(1);
    await expectTodos(view, ["fa-1"]);
  });

  // A plain no is final: the card resolves and no run starts to report the skip (7f9de0cdcb).
  test("denying leaves the call unrun, the card resolved and nothing said after", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await askForApproval(view, "dn-1", "Not added.");
    await screen.getByRole("button", { name: APPROVAL_COPY.deny }).click();
    await expect(
      screen.getByText(APPROVAL_COPY.needsApproval, { exact: false }),
    ).toHaveCount(0, {
      timeout: TURN_MS,
    });
    await expect(screen.getByTestId("chat-loading-row")).toHaveCount(0, {
      timeout: TURN_MS,
    });
    const live = await stillScreen(view, TURN_MS);
    await expectScreenOnlyGrew(view);
    expect(
      botLinesReading(live, "Not added."),
      "no run reports a plain no",
    ).toBe(0);
    expect(toolSections(live)).toBeLessThanOrEqual(1);
    await expectReloadMatches(view, live, TURN_MS);
    await expectTodos(view, [], ["dn-1"]);
  });

  test("an approval nobody answers expires on screen without a reload", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    test.setTimeout(SWEEP_MS + 3 * TURN_MS);
    await askForApproval(view, "ex-1", "Expired.");
    const conversationId = conversationIdOf(await browser.url());
    // A live run takes the expiry in as a new request, so the stub's scripted closing is refused.
    await expect
      .poll(() => runEnded(conversationId), { timeout: TURN_MS })
      .toBe(true);
    backdateApproval(conversationId);
    await expect(
      screen.getByText(APPROVAL_COPY.needsApproval, { exact: false }),
    ).toHaveCount(0, {
      timeout: SWEEP_MS,
    });
    await expect(
      screen.getByText("Expired", { exact: false }).first(),
    ).toBeVisible();
    const live = await settledScreen(view, "Expired.", TURN_MS);
    await expect(
      screen.getByText("delivery_instructions", { exact: false }),
      "the outcome note comms reads never reaches the screen",
    ).toHaveCount(0);
    await expectScreenOnlyGrew(view);
    await expectReloadMatches(view, live, TURN_MS);
  });

  test("a decision in one tab resolves the card in the other", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await askForApproval(view, "tw-1", "Decided elsewhere.");
    const firstTab = browser.tabs()[0];
    const secondTab = await browser.newTab();
    await recordScreen(view);
    await browser.goto(await firstTab.url());
    await expect(
      screen.getByText(APPROVAL_COPY.needsApproval, { exact: false }).first(),
    ).toBeVisible({
      timeout: TURN_MS,
    });
    await firstTab.activate();
    await screen.getByRole("button", { name: APPROVAL_COPY.approve }).click();
    await secondTab.activate();
    await expect(
      screen.getByText(APPROVAL_COPY.needsApproval, { exact: false }),
    ).toHaveCount(0, {
      timeout: TURN_MS,
    });
    await firstTab.activate();
    const onFirst = await settledScreen(view, "Decided elsewhere.", TURN_MS);
    await expect
      .poll(async () => currentScreen(view, secondTab), {
        timeout: TURN_MS,
      })
      .toEqual(onFirst);
    await expectScreenOnlyGrew(view, firstTab);
    await expectScreenOnlyGrew(view, secondTab);
  });
});
