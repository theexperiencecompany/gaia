/**
 * The steps every screen flow is built from: open a recorded chat, send a
 * scripted message, wait for a line, and finish by asserting the timeline only
 * grew, the server's order, and that a reload shows the same screen.
 */

import { expect } from "e2e";
import type { Account } from "./fixtures";
import { sendMessage, type View } from "./harness";
import { conversationIdOf, serverScreen } from "./screen-fixtures";
import {
  botLinesReading,
  currentScreen,
  expectReloadMatches,
  expectScreenOnlyGrew,
  type RenderedItem,
  recordScreen,
  settledScreen,
} from "./screen-timeline";

/** A screen flow's view, signed in as the test's own account so the API reads see what the page sees. */
export type ScreenView = View & { readonly account: Account };

export const TURN_MS = 90_000;
/** The worker's conversation sweep runs every minute; an expiry lands within two. */
export const SWEEP_MS = 150_000;
const CONVERSATION_URL = /\/c\/[0-9a-f-]{36}/;
export const BREAK = "<NEW_MESSAGE_BREAK>";
export const HOLD_MS = 15_000;

export const roles = (items: RenderedItem[]) => items.map((i) => i.role);
export const todo = (title: string) =>
  `[[tool:create_tasks {"tasks":[{"title":"${title}","who":"user"}]}]]`;
/** Work that holds the executor between its two to-dos: the window a mid-work action lands in. */
export const heldWork = (prefix: string, reply: string) =>
  `work ${todo(`${prefix}-1`)} [[wait:${HOLD_MS}]] ${todo(`${prefix}-2`)} [[say:${reply}]]`;

export async function openNewChat(view: View): Promise<void> {
  await recordScreen(view);
  await view.app.open("/c");
}

export async function sendAndOpen(view: View, text: string): Promise<void> {
  await sendMessage(view, text);
  await expect(view.browser).toHaveURL(CONVERSATION_URL, {
    timeout: TURN_MS,
  });
}

export async function untilBotLine(
  view: View,
  line: string,
  count = 1,
): Promise<void> {
  await expect
    .poll(async () => botLinesReading(await currentScreen(view), line), {
      timeout: TURN_MS,
    })
    .toBeGreaterThanOrEqual(count);
}

/** Settle on `lastLine`, assert the live timeline only grew, reload, and assert the same screen comes back. */
export async function finish(
  view: ScreenView,
  lastLine: string,
): Promise<RenderedItem[]> {
  const live = await settledScreen(view, lastLine, TURN_MS);
  await expectScreenOnlyGrew(view);
  await expectServerOrder(view, live);
  await expectReloadMatches(view, live, TURN_MS);
  return live;
}

/** The rendered items are the server's screen items, in the server's seq order. */
async function expectServerOrder(
  view: ScreenView,
  live: RenderedItem[],
): Promise<void> {
  const server = await serverScreen(
    view.account,
    conversationIdOf(await view.browser.url()),
  );
  const shown = new Set(live.map((i) => i.id));
  expect(
    live.map((i) => `${i.kind}:${i.id}`),
    "the web renders the server's items in the server's order",
  ).toEqual(
    server.filter((i) => shown.has(i.id)).map((i) => `${i.kind}:${i.id}`),
  );
}

/** Every user item sits above the replies to it: the first item is the user's, and user items keep send order. */
export function expectUserOrder(items: RenderedItem[], sent: string[]): void {
  expect(items[0].role).toBe("user");
  const users = items.filter((i) => i.role === "user").map((i) => i.text);
  expect(users).toEqual(sent.map((text) => expect.stringContaining(text)));
}

/** Open the Tasks page, where the user sees which calls ran, and assert each title is listed or not. */
export async function expectTodos(
  view: View,
  listed: string[],
  absent: string[] = [],
): Promise<void> {
  await view.app.open("/tasks");
  for (const title of listed) {
    const todo = view.screen.getByText(title);
    await expect(todo, `"${title}" was created`).toHaveCount(1);
    await expect(todo, `"${title}" was created`).toBeVisible({
      timeout: TURN_MS,
    });
  }
  for (const title of absent) {
    await expect(
      view.screen.getByText(title),
      `"${title}" was never created`,
    ).toHaveCount(0);
  }
}
