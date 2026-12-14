import type { BrowserTab } from "@e2e-dev/web";
import { expect } from "e2e";
import { test } from "./support/fixtures";
import {
  API_BASE_URL,
  SIM_ENABLED,
  sendMessage,
  type View,
} from "./support/harness";
import {
  answerInEach,
  askBefore,
  conversationIdOf,
  seedInAppNotification,
} from "./support/screen-fixtures";
import {
  captureErrors,
  currentScreen,
  expectScreenOnlyGrew,
  pageErrors,
  type RenderedItem,
  recordScreen,
  settledScreen,
} from "./support/screen-timeline";

/**
 * Every surface that shows a conversation item outside the chat (pins, search,
 * the conversation list, notifications, a todo's workflow) shows the same
 * thing the chat does, and updates live from the server's push, not a poll.
 */

const TURN_MS = 90_000;
const CONVERSATION_URL = /\/c\/[0-9a-f-]{36}/;

/** A word no other conversation contains, so search and pins match exactly one item. */
const marker = (name: string) => `${name}${Date.now().toString(36)}`;

async function chatTurn(
  view: View,
  text: string,
  lastLine: string,
): Promise<RenderedItem[]> {
  await recordScreen(view);
  await view.app.open("/c");
  await sendMessage(view, text);
  await expect(view.browser).toHaveURL(CONVERSATION_URL, {
    timeout: TURN_MS,
  });
  const live = await settledScreen(view, lastLine, TURN_MS);
  await expectScreenOnlyGrew(view);
  return live;
}

const replyTo = (live: RenderedItem[], line: string): RenderedItem => {
  const reply = live.find(
    (i) => i.kind === "reply" && i.text.split("\n").includes(line),
  );
  if (!reply)
    throw new Error(`no reply reading "${line}" in ${JSON.stringify(live)}`);
  return reply;
};

/** The unread count beside the header's notification bell. */
async function unreadBadge(view: View, tab?: BrowserTab): Promise<number> {
  if (tab) await tab.activate();
  return view.browser.evaluate(() => {
    const bell = document.querySelector('[aria-label="Notifications"]');
    return Number(bell?.textContent?.replace(/\D/g, "") || 0);
  });
}

test.describe("screen surfaces", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 4 * TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  test("a pinned reply on the pins page reads exactly as the chat item", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const word = marker("pinme");
    const live = await chatTurn(
      view,
      `pin this [[say:${word} is pinned.]]`,
      `${word} is pinned.`,
    );
    const reply = replyTo(live, `${word} is pinned.`);
    const conversationId = conversationIdOf(await browser.url());
    const pinned = await fetch(
      `${API_BASE_URL}/conversations/${conversationId}/messages/${reply.id}/pin`,
      {
        method: "PUT",
        headers: { "content-type": "application/json", ...account.headers },
        body: JSON.stringify({ pinned: true }),
      },
    );
    expect(pinned.ok, await pinned.text()).toBe(true);

    await app.open("/pins");
    // Screen item ids repeat across conversations (`1.1:reply`), so the card
    // that links this reply is the one that also names this conversation.
    const card = browser.locator(
      `a[href*="messageId=${reply.id}"][href*="/c/${conversationId}"]`,
    );
    await expect(card).toHaveCount(1, { timeout: TURN_MS });
    await expect(card).toContainText(reply.text);
    await card.click();
    await expect(browser).toHaveURL(new RegExp(`/c/${conversationId}`));
    await expect
      .poll(
        async () =>
          (await currentScreen(view)).find((i) => i.id === reply.id)?.text,
        {
          timeout: TURN_MS,
        },
      )
      .toBe(reply.text);
  });

  test("a search hit is the chat item it names", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const word = marker("findme");
    const live = await chatTurn(
      view,
      `remember ${word} [[say:Noted.]]`,
      "Noted.",
    );
    const asked = live.find((i) => i.kind === "user");
    if (!asked) throw new Error("no user item");
    const conversationId = conversationIdOf(await browser.url());

    const response = await fetch(`${API_BASE_URL}/search?query=${word}`, {
      headers: account.headers,
    });
    expect(response.ok).toBe(true);
    const { messages } = (await response.json()) as {
      messages: { conversation_id: string; item: { id: string } }[];
    };
    expect(messages.map((m) => [m.conversation_id, m.item.id])).toEqual([
      [conversationId, asked.id],
    ]);

    await app.open("/c");
    // The command menu is a lazy chunk; a click before it loads opens nothing.
    const searchBox = screen.getByPlaceholder("Search or run a command...", {
      exact: false,
    });
    await expect(async () => {
      await screen.getByRole("button", { name: "Search", exact: true }).click();
      await expect(searchBox).toBeVisible({ timeout: 2_000 });
    }).toPass({ timeout: TURN_MS });
    await searchBox.fill(word);
    const hit = screen.getByRole("option").filter({ hasText: word });
    await expect(hit).toHaveCount(1, { timeout: TURN_MS });
    await hit.click();
    await expect(browser).toHaveURL(new RegExp(`/c/${conversationId}`));
    await expect
      .poll(
        async () =>
          (await currentScreen(view)).find((i) => i.id === asked.id)?.text,
        {
          timeout: TURN_MS,
        },
      )
      .toBe(asked.text);
  });

  test("the conversation list shows a new message without polling", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const listReads: string[] = [];
    await browser.route(
      { method: "GET", url: /\/api\/v1\/conversations(\?|$)/ },
      async (route) => {
        listReads.push(route.request.url);
        await route.fallback();
      },
    );
    const word = marker("listed");
    await recordScreen(view);
    await app.open("/c");
    await expect(
      screen.getByRole("link", { name: "Create new chat", exact: false }),
    ).toBeVisible({
      timeout: TURN_MS,
    });
    await sendMessage(view, `${word} [[say:Listed.]]`);
    await expect(browser).toHaveURL(CONVERSATION_URL, { timeout: TURN_MS });
    const conversationId = conversationIdOf(await browser.url());
    const row = browser.locator(`a[href$="/c/${conversationId}"]`);
    await expect(
      row.first(),
      "the new conversation joins the list",
    ).toBeVisible({
      timeout: TURN_MS,
    });
    await settledScreen(view, "Listed.", TURN_MS);
    // An idle page that re-reads the list is polling; hold still long enough to see one.
    const readsWhenIdle = listReads.length;
    await new Promise((resolve) => setTimeout(resolve, 20_000));
    expect(listReads.length - readsWhenIdle, "an idle list does not poll").toBe(
      0,
    );
  });

  // Every load used to log "Maximum update depth exceeded" once ~26 cached conversations synced at once.
  test("a page load that syncs many changed conversations lists them without a render loop", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const ids = Array.from({ length: 30 }, () => crypto.randomUUID());
    await answerInEach(account, ids, marker("cached"));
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
      timeout: TURN_MS,
    });
    // Each conversation changes while the page is away; the next load syncs all of them.
    await app.open(new URL(API_BASE_URL).origin);
    await answerInEach(account, ids, marker("changed"));
    await captureErrors(view);
    const syncsBefore = syncs.length;
    await app.open("/c");
    await expect(newest).toBeVisible({ timeout: TURN_MS });
    await expect
      .poll(() => syncs.length, { timeout: TURN_MS })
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
    await seedInAppNotification(account, marker("notify"));
    await app.open("/c");
    const firstTab = browser.tabs()[0];
    const secondTab = await browser.newTab();
    await app.open("/c");
    await expect
      .poll(() => unreadBadge(view, firstTab), { timeout: TURN_MS })
      .toBeGreaterThan(0);
    await expect
      .poll(() => unreadBadge(view, secondTab), { timeout: TURN_MS })
      .toBeGreaterThan(0);

    await firstTab.activate();
    await screen
      .getByRole("button", { name: "Notifications", exact: false })
      .click();
    await screen
      .getByRole("button", { name: "Mark all as read", exact: false })
      .click();
    await expect
      .poll(() => unreadBadge(view, firstTab), { timeout: TURN_MS })
      .toBe(0);
    await expect
      .poll(() => unreadBadge(view, secondTab), {
        timeout: TURN_MS,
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
    const title = marker("wf");
    await chatTurn(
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
      timeout: TURN_MS,
    });
    await expect(
      screen.getByText("Suggested Workflow", { exact: false }),
    ).toBeVisible({
      timeout: TURN_MS,
    });
    await screen
      .getByRole("button", { name: "Generate Workflow", exact: false })
      .click();
    await expect(
      screen.getByText("Generating...", { exact: false }),
    ).toBeVisible({
      timeout: TURN_MS,
    });
    // The scripted model cannot write a GeneratedWorkflow, so generation ends failed
    // under sim; what this pins is that the worker's outcome reaches the open page live.
    await expect(
      screen
        .getByRole("button", { name: "Regenerate", exact: true })
        .or(
          screen.getByText("Generation failed. Try again?", { exact: false }),
        ),
      "the generation outcome is pushed to the open todo",
    ).toBeVisible({ timeout: TURN_MS });
    await expect(
      screen.getByText("Generating...", { exact: false }),
    ).toHaveCount(0);
  });
});
