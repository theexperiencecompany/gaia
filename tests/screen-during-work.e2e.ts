import { expect } from "e2e";
import { APPROVAL_COPY } from "../apps/web/src/features/chat/constants/approvalCopy";
import { test } from "./support/fixtures";
import {
  loadingRow,
  MODEL_ERROR_LINE,
  SIM_ENABLED,
  sendMessage,
} from "./support/harness";
import { askBefore } from "./support/screen-fixtures";
import {
  expectTodos,
  expectUserOrder,
  finish,
  HOLD_MS,
  heldWork,
  openNewChat,
  sendAndOpen,
  TURN_MS,
  todo,
  untilBotLine,
} from "./support/screen-flows";
import {
  botLinesReading,
  currentScreen,
  toolSections,
} from "./support/screen-timeline";

/**
 * What a user sends or taps while GAIA is still working: a side question, an
 * addition, a stop, an approval with a change. Each flow asserts what the
 * screen shows while the work runs and after, the same way screen-over-time does.
 */

test.describe("screen during work", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 5 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  // Bugs 1 and 15: a side question during comms' own lookup threw the lookup away.
  test("a side question while GAIA is looking something up is answered, and so is the lookup", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    // The lookup is comms' own tool, then the model holds its write-up: the side question lands mid-run.
    await sendAndOpen(
      view,
      `research artemis [[tool:web_search_tool {"query_text":"artemis news"}]] [[wait:${HOLD_MS}]] [[say:Research summary.]]`,
    );
    // Sent once the lookup's result is on screen, while the model holds its write-up.
    await expect
      .poll(
        async () => (await currentScreen(view)).some((i) => i.role === "bot"),
        { timeout: TURN_MS },
      )
      .toBe(true);
    await expect(loadingRow(view)).toBeVisible();
    await sendMessage(view, "quick side question: 15% of 240? [[say:36.]]");
    await untilBotLine(view, "36.");
    const live = await finish(view, "Research summary.");
    expectUserOrder(live, ["research artemis", "quick side question"]);
    expect(
      botLinesReading(live, "Research summary."),
      "the lookup is still written up, once",
    ).toBe(1);
    expect(botLinesReading(live, "36."), "the side question answered").toBe(1);
  });

  test("an addition during running work joins that work, and one result covers it", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, heldWork("ad", "Pantry stocked."));
    await untilBotLine(view, "ad-1");
    await sendMessage(
      view,
      `also add oat milk ${todo("ad-oat")} [[say:Oat milk too.]]`,
    );
    const live = await finish(view, "Oat milk too.");
    expectUserOrder(live, ["work", "also add oat milk"]);
    expect(toolSections(live), "the addition ran inside the running work").toBe(
      1,
    );
    for (const title of ["ad-1", "ad-2", "ad-oat"]) {
      expect(botLinesReading(live, title), `${title} ran once`).toBe(1);
    }
    expect(botLinesReading(live, "Oat milk too."), "one result").toBe(1);
  });

  // A stop must leave the work's thread one the model accepts: the stub, like a real
  // provider, refuses a thread holding a call with no result, which failed every later run.
  test("a stop while a subagent is working leaves the chat able to run new work", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    // Under the API's 45 s first-chunk deadline: a silent hold that long is a
    // stalled stream, and the sim's fallback is the same stub holding again.
    const subagentTask = `look into it [[wait:${2 * HOLD_MS}]] [[say:Sub done.]]`;
    await openNewChat(view);
    await sendAndOpen(
      view,
      `research [[tool:spawn_subagent ${JSON.stringify({ task: subagentTask, background: false })}]] [[say:Never said.]]`,
    );
    // The subagent's model holds its step while the stop lands.
    await expect(loadingRow(view)).toHaveText(/Working on part of it/, {
      timeout: TURN_MS,
    });
    await screen
      .getByRole("button", { name: "Stop generation", exact: false })
      .click();
    await expect(
      screen.getByText("Stopped", { exact: false }).first(),
    ).toBeVisible({
      timeout: TURN_MS,
    });
    await expect(loadingRow(view)).toHaveCount(0, { timeout: TURN_MS });

    await sendMessage(
      view,
      `next ${todo("after-stop")} [[say:Added after-stop.]]`,
    );
    const live = await finish(view, "Added after-stop.");
    expect(botLinesReading(live, "after-stop"), "the new work ran").toBe(1);
    expect(botLinesReading(live, "Never said.")).toBe(0);
    await expect(screen.getByText(MODEL_ERROR_LINE)).toHaveCount(0);
  });
});

test.describe("screen during work — approvals", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 5 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, ["create_todo"]));

  // Review #5: a note typed on the card was dropped and Approve ran the call as it stood.
  test("approving with a note asks again with the change, and the unchanged call never runs", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, `${todo("note-plain")} [[say:Added it.]]`);
    const card = screen
      .getByText(APPROVAL_COPY.needsApproval, { exact: false })
      .first();
    await expect(card).toBeVisible({ timeout: TURN_MS });
    // The note is the change; under the stub it scripts the work's next step.
    await screen
      .getByPlaceholder(APPROVAL_COPY.feedbackPlaceholder, {
        exact: false,
      })
      .fill(
        `call it note-changed ${todo("note-changed")} [[say:Added the changed one.]]`,
      );
    await screen.getByRole("button", { name: APPROVAL_COPY.approve }).click();

    await expect(
      screen.getByText("Add “note-changed” to your todos", { exact: false }),
      "the work asks again with the change",
    ).toBeVisible({ timeout: TURN_MS });
    await expect(
      screen.getByText(APPROVAL_COPY.needsApproval, { exact: false }),
    ).toHaveCount(1);
    await screen.getByRole("button", { name: APPROVAL_COPY.approve }).click();
    await finish(view, "Added the changed one.");
    await expectTodos(view, ["note-changed"], ["note-plain"]);
  });
});
