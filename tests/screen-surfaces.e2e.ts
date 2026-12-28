import { expect } from "e2e";
import { test } from "./support/fixtures";
import { API_BASE_URL, SIM_ENABLED, sendMessage } from "./support/harness";
import {
  askBefore,
  CONVERSATION_URL,
  conversationIdOf,
  SCREEN_TURN_MS,
  screenChatTurn,
  screenMarker,
} from "./support/screen-fixtures";
import {
  currentScreen,
  type RenderedItem,
  recordScreen,
  settledScreen,
} from "./support/screen-timeline";

/**
 * Surfaces that mirror a conversation item outside chat (pins, search,
 * conversation list) read the same item and update without polling.
 */

const replyTo = (live: RenderedItem[], line: string): RenderedItem => {
  const reply = live.find(
    (i) => i.kind === "reply" && i.text.split("\n").includes(line),
  );
  if (!reply)
    throw new Error(`no reply reading "${line}" in ${JSON.stringify(live)}`);
  return reply;
};

test.describe("screen surfaces", {
  tags: ["screen"],
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
  timeout: 4 * SCREEN_TURN_MS,
}, () => {
  test.beforeEach(async ({ account }) => askBefore(account, []));

  test("a pinned reply on the pins page reads exactly as the chat item", async ({
    account,
    app,
    screen,
    browser,
  }) => {
    const view = { account, app, screen, browser };
    const word = screenMarker("pinme");
    const live = await screenChatTurn(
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
    await expect(card).toHaveCount(1, { timeout: SCREEN_TURN_MS });
    await expect(card).toContainText(reply.text);
    await card.click();
    await expect(browser).toHaveURL(new RegExp(`/c/${conversationId}`));
    await expect
      .poll(
        async () =>
          (await currentScreen(view)).find((i) => i.id === reply.id)?.text,
        {
          timeout: SCREEN_TURN_MS,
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
    const word = screenMarker("findme");
    const live = await screenChatTurn(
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
    }).toPass({ timeout: SCREEN_TURN_MS });
    await searchBox.fill(word);
    const hit = screen.getByRole("option").filter({ hasText: word });
    await expect(hit).toHaveCount(1, { timeout: SCREEN_TURN_MS });
    await hit.click();
    await expect(browser).toHaveURL(new RegExp(`/c/${conversationId}`));
    await expect
      .poll(
        async () =>
          (await currentScreen(view)).find((i) => i.id === asked.id)?.text,
        {
          timeout: SCREEN_TURN_MS,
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
    const word = screenMarker("listed");
    await recordScreen(view);
    await app.open("/c");
    await expect(
      screen.getByRole("link", { name: "Create new chat", exact: false }),
    ).toBeVisible({
      timeout: SCREEN_TURN_MS,
    });
    await sendMessage(view, `${word} [[say:Listed.]]`);
    await expect(browser).toHaveURL(CONVERSATION_URL, {
      timeout: SCREEN_TURN_MS,
    });
    const conversationId = conversationIdOf(await browser.url());
    const row = browser.locator(`a[href$="/c/${conversationId}"]`);
    await expect(
      row.first(),
      "the new conversation joins the list",
    ).toBeVisible({
      timeout: SCREEN_TURN_MS,
    });
    await settledScreen(view, "Listed.", SCREEN_TURN_MS);
    // An idle page that re-reads the list is polling; hold still long enough to see one.
    const readsWhenIdle = listReads.length;
    await new Promise((resolve) => setTimeout(resolve, 20_000));
    expect(listReads.length - readsWhenIdle, "an idle list does not poll").toBe(
      0,
    );
  });
});
