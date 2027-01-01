import { expect } from "e2e";
import { test } from "./support/fixtures";
import {
  COMPOSER_PLACEHOLDER,
  loadingRow,
  SIM_ENABLED,
  sendMessage,
  WEB_BASE_URL,
} from "./support/harness";
import { askBefore, conversationIdOf } from "./support/screen-fixtures";
import {
  BREAK,
  expectUserOrder,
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
  settledScreen,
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
    // A box replaced when the chat opens drops whatever is typed into it just then.
    const box = screen.getByPlaceholder(COMPOSER_PLACEHOLDER, { exact: false });
    await box.click();
    await browser.evaluate(() => {
      document.activeElement?.setAttribute("data-first-box", "");
      return null;
    });
    const words = ["first", "second", "third"];
    await sendAndOpen(view, `${words[0]} [[wait:3000]] [[say:Reply one.]]`);
    await sendMessage(view, `${words[1]} [[wait:3000]] [[say:Reply two.]]`);
    await sendMessage(view, `${words[2]} [[say:Reply three.]]`);
    await expect(
      screen.getByText("Reply three.").first(),
      "the burst is answered",
    ).toBeVisible({ timeout: TURN_MS });
    expect(
      await browser.evaluate(
        () => document.activeElement?.hasAttribute("data-first-box") ?? false,
      ),
      "the message box the burst was typed into is still there, focused",
    ).toBe(true);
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
});
