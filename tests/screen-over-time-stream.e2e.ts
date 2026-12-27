import { expect } from "e2e";
import { test } from "./support/fixtures";
import {
  firstShownAt,
  loadingGaps,
  loadingRow,
  longestBlindWorkMs,
  MODEL_ERROR_LINE,
  SIM_ENABLED,
  sendMessage,
  watchConversation,
} from "./support/harness";
import { askBefore } from "./support/screen-fixtures";
import {
  finish,
  heldWork,
  openNewChat,
  roles,
  sendAndOpen,
  TURN_MS,
  todo,
  untilBotLine,
} from "./support/screen-flows";
import {
  botLinesReading,
  currentScreen,
  expectReloadMatches,
  expectScreenOnlyGrew,
  recordScreen,
  settledScreen,
  timeline,
} from "./support/screen-timeline";

/**
 * Streaming, recovery, reload, multi-tab and ordering invariants for the chat
 * screen (split from screen-over-time.e2e.ts so every CI shard runs multiple
 * spec files across parallel workers).
 */

test.describe("screen over time — stream & recovery", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 5 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  test("stopping mid-work shows Stopped and nothing on screen vanishes", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, heldWork("st", "Never said."));
    await untilBotLine(view, "st-1");
    // The front door acknowledges with the scripted text at hand-off; nothing may follow the stop.
    const acknowledged = botLinesReading(
      await currentScreen(view),
      "Never said.",
    );
    await screen
      .getByRole("button", { name: "Stop generation", exact: false })
      .click();
    await expect(
      screen.getByText("Stopped", { exact: false }).first(),
    ).toBeVisible({
      timeout: TURN_MS,
    });
    await expect(loadingRow(view)).toHaveCount(0, { timeout: TURN_MS });
    const live = await settledScreen(view, "st-1", TURN_MS);
    await expectScreenOnlyGrew(view);
    expect(
      botLinesReading(live, "st-2"),
      "the stopped work did not continue",
    ).toBe(0);
    expect(
      botLinesReading(live, "Never said."),
      "no reply after the stop",
    ).toBe(acknowledged);
    await expectReloadMatches(view, live, TURN_MS);
  });

  test("a reload mid-reply resumes the same items in the same order", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    const words = Array.from({ length: 40 }, (_, i) => `w${i}`).join(" ");
    await sendAndOpen(view, `stream it [[pace:150]] [[say:${words} end.]]`);
    await expect
      .poll(async () => (await currentScreen(view)).length, {
        timeout: TURN_MS,
      })
      .toBeGreaterThan(1);
    const before = await currentScreen(view);
    await expectScreenOnlyGrew(view);
    await browser.reload();
    const live = await settledScreen(view, `${words} end.`, TURN_MS);
    await expectScreenOnlyGrew(view);
    expect(live.map((i) => i.id).slice(0, before.length)).toEqual(
      before.map((i) => i.id),
    );
    expect(roles(live)).toEqual(["user", "bot"]);
    await expectReloadMatches(view, live, TURN_MS);
  });

  test("two tabs on one chat show the same items in the same order, live", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, "hello [[say:First turn.]]");
    await settledScreen(view, "First turn.", TURN_MS);
    const firstTab = browser.tabs()[0];
    const secondTab = await browser.newTab();
    await recordScreen(view);
    await browser.goto(await firstTab.url());
    await settledScreen(view, "First turn.", TURN_MS);

    await firstTab.activate();
    await sendMessage(view, `more ${todo("tt-1")} [[say:Second turn.]]`);
    const onFirst = await settledScreen(view, "Second turn.", TURN_MS);
    await expect
      .poll(async () => currentScreen(view, secondTab), {
        timeout: TURN_MS,
      })
      .toEqual(onFirst);
    await expectScreenOnlyGrew(view, firstTab);
    await expectScreenOnlyGrew(view, secondTab);
  });

  test("a failed reply keeps its streamed text and cards in place", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(
      view,
      `${todo("ff-1")} [[say:Partial progress.]] [[fail:provider dropped the stream]]`,
    );
    await expect(screen.getByText(MODEL_ERROR_LINE)).toBeVisible({
      timeout: TURN_MS,
    });
    const live = await finish(view, "Partial progress.");
    expect(botLinesReading(live, "ff-1")).toBe(1);
    // The model call is retried after the break: each attempt streams the same words, shown once.
    expect(botLinesReading(live, "Partial progress.")).toBe(1);
  });

  test("Retry on a failed reply resends that reply's message, not an earlier one", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, "one [[say:First fine.]]");
    await settledScreen(view, "First fine.", TURN_MS);
    await sendMessage(
      view,
      "two [[say:Second partial.]] [[fail:provider dropped the stream]]",
    );
    // Every user message carries its own Retry; this is the failed reply's.
    const failed = browser
      .locator('xpath=//span[contains(text(), "finish that reply")]/..')
      .getByRole("button", { name: "Retry", exact: false });
    await expect(failed).toBeVisible({ timeout: TURN_MS });
    const before = await currentScreen(view);
    const attemptsBefore = botLinesReading(before, "Second partial.");
    await failed.click();
    await expect
      .poll(
        async () =>
          botLinesReading(await currentScreen(view), "Second partial."),
        {
          timeout: TURN_MS,
          message: "the retry re-ran the failed message",
        },
      )
      .toBeGreaterThan(attemptsBefore);
    const live = await settledScreen(view, "Second partial.", TURN_MS);
    await expectScreenOnlyGrew(view);
    expect(
      botLinesReading(live, "First fine."),
      "the earlier message was not resent",
    ).toBe(1);
    expect(live.filter((i) => i.role === "user").map((i) => i.text)).toEqual(
      before.filter((i) => i.role === "user").map((i) => i.text),
    );
  });

  test("the loading line stays up for the whole time work streams", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    const watch = await watchConversation(view, ["ld-1", "ld-2"]);
    await sendAndOpen(view, heldWork("ld", "Loaded."));
    await untilBotLine(view, "ld-2");
    await settledScreen(view, "Loaded.", TURN_MS);
    const samples = await watch.stop();
    // Work streams from its first card until its last shows; the turn may end in that same reading.
    expect(
      loadingGaps(
        samples,
        firstShownAt(samples, "ld-1"),
        firstShownAt(samples, "ld-2") - 1,
      ),
      "no moment of running work without the loading line",
    ).toEqual([]);
    expect(
      longestBlindWorkMs(samples),
      "nothing grows while the line is hidden",
    ).toBeLessThan(1_000);
  });

  test("a pending send becomes the server's user item in place, without moving", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, "first [[say:Got the first.]]");
    await settledScreen(view, "Got the first.", TURN_MS);
    await sendMessage(view, "second [[say:Got the second.]]");
    await settledScreen(view, "Got the second.", TURN_MS);
    const frames = await timeline(view);
    const positions = frames.flatMap((frame) => {
      const at = frame.items.findIndex(
        (i) => i.role === "user" && i.text.startsWith("second"),
      );
      return at < 0 ? [] : [`${at}:${frame.items[at].id}`];
    });
    expect(positions.length, "the send showed at once").toBeGreaterThan(0);
    expect(
      new Set(positions),
      "one id at one position, pending to delivered",
    ).toEqual(new Set([positions[0]]));
    const live = await finish(view, "Got the second.");
    const pendingId = live.find(
      (i) => i.role === "user" && i.text.startsWith("second"),
    )?.id;
    if (!pendingId) throw new Error("the second send has no server item id");
    expect(
      positions[0].split(":")[1],
      "the server item kept the pending send's id",
    ).toBe(pendingId);
  });

  test("a reply, then work, then a reply render in the server's order", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, "say hi [[say:Hi first.]]");
    await settledScreen(view, "Hi first.", TURN_MS);
    await sendMessage(view, `now work ${todo("ord-1")} [[say:Work reply.]]`);
    await settledScreen(view, "ord-1", TURN_MS);
    await sendMessage(view, "and again [[say:Last reply.]]");
    const live = await finish(view, "Last reply.");
    const kinds = live.map((i) => i.kind);
    const work = kinds.indexOf("work");
    expect(work, "the work is on screen").toBeGreaterThan(0);
    expect(kinds.slice(0, work)).toContain("reply");
    expect(kinds.slice(work + 1)).toContain("reply");
  });
});
