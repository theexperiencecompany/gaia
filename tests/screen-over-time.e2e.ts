import { expect } from "e2e";
import { APPROVAL_COPY } from "../libs/shared/ts/src/chat/approvalCopy";
import { test } from "./support/fixtures";
import {
  firstShownAt,
  loadingGaps,
  loadingRow,
  longestBlindWorkMs,
  MODEL_ERROR_LINE,
  SIM_ENABLED,
  sendMessage,
  type View,
  WEB_BASE_URL,
  watchConversation,
} from "./support/harness";
import {
  askBefore,
  backdateApproval,
  conversationIdOf,
  runEnded,
} from "./support/screen-fixtures";
import {
  BREAK,
  expectTodos,
  expectUserOrder,
  finish,
  HOLD_MS,
  heldWork,
  openNewChat,
  roles,
  SWEEP_MS,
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
  stillScreen,
  timeline,
  toolSections,
} from "./support/screen-timeline";

/**
 * The server owns the conversation screen and pushes patches; the web renders
 * them. Each flow scripts the model (sim stub), records the rendered items at
 * every DOM change, and asserts the screen only grew — nothing reordered,
 * vanished or doubled — and that a reload shows exactly what was live.
 */

test.describe("screen over time — chat", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 5 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  test("a single reply lands under its question", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, "hi [[say:Hello there.]]");
    const live = await finish(view, "Hello there.");
    expect(roles(live)).toEqual(["user", "bot"]);
    expect(live[1].text).toBe("Hello there.");
  });

  test("a second turn's reply lands under the second question, not above it", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, "one [[say:Answer one.]]");
    await settledScreen(view, "Answer one.", TURN_MS);
    await sendMessage(view, "two [[say:Answer two.]]");
    const live = await finish(view, "Answer two.");
    expectUserOrder(live, ["one", "two"]);
    const second = live.findIndex(
      (i) => i.role === "user" && i.text.startsWith("two"),
    );
    const answer = live.findIndex(
      (i) => i.role === "bot" && i.text.includes("Answer two."),
    );
    expect(answer).toBeGreaterThan(second);
  });

  // Once a reply shows text it is committed: a message arriving while it still streams is never
  // folded into it, and gets its own reply under it.
  test("a message sent while a reply is still streaming gets its own reply under it", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    const first = "Alpha beta gamma delta epsilon zeta eta theta iota kappa.";
    await sendAndOpen(view, `one [[pace:300]] [[say:${first}]]`);
    await expect
      .poll(
        async () =>
          (await currentScreen(view)).some(
            (i) => i.role === "bot" && i.text.startsWith("Alpha"),
          ),
        { timeout: TURN_MS },
      )
      .toBe(true);
    expect(
      botLinesReading(await currentScreen(view), first),
      "the first reply is still streaming when the second message is sent",
    ).toBe(0);
    await sendMessage(view, "two [[say:Answer two.]]");
    const live = await finish(view, "Answer two.");
    expectUserOrder(live, ["one", "two"]);
    expect(roles(live), "each message has its own reply, under it").toEqual([
      "user",
      "bot",
      "user",
      "bot",
    ]);
    expect(live[1].text).toBe(first);
    expect(live[3].text).toBe("Answer two.");
  });

  test("a hand-off preamble stays on screen and the reply follows below it", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(
      view,
      `[[pace:40]] [[narrate:Let me check that.]] ${todo("pa-1")} [[say:Checked it.]]`,
    );
    const live = await finish(view, "Checked it.");
    expect(
      botLinesReading(live, "Let me check that."),
      "the preamble stays, once",
    ).toBe(1);
    const said = live
      .filter((item) => item.role === "bot")
      .flatMap((item) => item.text.split("\n"));
    expect(
      said.findIndex((line) => line.includes("Checked it.")),
      "the reply follows below the preamble",
    ).toBeGreaterThan(
      said.findIndex((line) => line.includes("Let me check that.")),
    );
    expect(toolSections(live)).toBe(1);
  });

  test("a multi-bubble reply streams its parts in order under its question", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(
      view,
      `three parts [[pace:40]] [[say:Part one.${BREAK}Part two.${BREAK}Part three.]]`,
    );
    const live = await finish(view, "Part three.");
    expect(live[0].role).toBe("user");
    const lines = live.slice(1).flatMap((i) => i.text.split("\n"));
    expect(lines.filter((l) => l.startsWith("Part "))).toEqual([
      "Part one.",
      "Part two.",
      "Part three.",
    ]);
  });

  test("a reply with tools shows one section with one card per call, each with its output", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(
      view,
      `two todos ${todo("rt-1")} ${todo("rt-2")} [[say:Both added.]]`,
    );
    const live = await finish(view, "Both added.");
    expect(toolSections(live), "one tool section for one piece of work").toBe(
      1,
    );
    // A todo card renders the todo the call returned: it opens that todo.
    for (const title of ["rt-1", "rt-2"]) {
      expect(botLinesReading(live, title)).toBe(1);
      await expect(
        screen.getByRole("button", { name: title, exact: false }),
      ).toHaveCount(1);
    }
    await screen.getByRole("button", { name: "rt-2", exact: false }).click();
    await expect(
      screen.getByRole("heading", {
        level: 1,
        name: "rt-2",
        exact: false,
      }),
      "the card carries the created todo",
    ).toBeVisible();
  });

  // Bugs 26 and 27: a reply naming a file showed its sandbox path, linked the wrong
  // host, and its streamed text was cut back to "Saved" when the path resolved.
  test("a reply naming a saved file shows the file linked to the chat, never its sandbox path", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(
      view,
      "save it [[pace:40]] [[say:Saved it to /workspace/sessions/s1/artifacts/notes.txt for you.]]",
    );
    const live = await finish(view, "Saved it to notes.txt for you.");
    expect(
      live.filter((i) => i.role === "bot" && i.text.includes("/workspace/")),
      "no sandbox path on screen",
    ).toEqual([]);
    await expect(
      browser
        .locator('[data-screen-item-kind="reply"]')
        .getByRole("link", { name: "notes.txt", exact: false }),
      "the file opens its conversation in the web app",
    ).toHaveAttribute(
      "href",
      `${WEB_BASE_URL}/c/${conversationIdOf(await browser.url())}`,
    );
    // The sim stack has no file storage: the conversation still goes on.
    await sendMessage(view, "and next? [[say:Next one.]]");
    await finish(view, "Next one.");
  });

  // Each message joining an uncommitted attempt restarts it, and every reply but the last
  // holds, so the third arrives before anything commits: one reply answers all three, under
  // the last. A message the step drops leaves no reply.
  test("three messages sent in a burst are answered by one reply under the last", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    const words = ["first", "second", "third"];
    await sendAndOpen(view, `${words[0]} [[wait:3000]] [[say:Reply one.]]`);
    await sendMessage(view, `${words[1]} [[wait:3000]] [[say:Reply two.]]`);
    await sendMessage(view, `${words[2]} [[say:Reply three.]]`);
    const live = await finish(view, "Reply three.");
    expectUserOrder(live, words);
    expect(roles(live), "one reply answers the burst, under it").toEqual([
      "user",
      "user",
      "user",
      "bot",
    ]);
    expect(live[3].text).toBe("Reply three.");
  });

  test("a side question during running work is answered while the work keeps its one section", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    await openNewChat(view);
    await sendAndOpen(view, heldWork("sq", "Work done."));
    await untilBotLine(view, "sq-1");
    await sendMessage(view, "quick question [[say:Side answer.]]");
    await untilBotLine(view, "Side answer.");
    expect(
      botLinesReading(await currentScreen(view), "sq-2"),
      "the answer came while the work still ran",
    ).toBe(0);
    await expect(loadingRow(view)).toBeVisible();
    const live = await finish(view, "Work done.");
    expectUserOrder(live, ["work", "quick question"]);
    expect(toolSections(live), "the work is one section").toBe(1);
    expect(botLinesReading(live, "sq-1")).toBe(1);
    expect(botLinesReading(live, "sq-2")).toBe(1);
    // The result sits below the side question, so it quotes the message that asked for the
    // work; the side answer sits right under its own question and quotes nothing.
    const replyReading = (line: string) =>
      live.find((i) => i.kind === "reply" && i.text.split("\n").includes(line))
        ?.text ?? "";
    expect(replyReading("Work done."), "the result quotes its ask").toMatch(
      /^You\nwork /m,
    );
    expect(
      replyReading("Side answer."),
      "the side answer quotes nothing",
    ).not.toMatch(/^You$/m);
  });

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
