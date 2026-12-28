/**
 * Server-side setup the screen flows need and the UI cannot reach: the dev
 * account's approval preferences, an approval's expiry, and reads of what the
 * API holds. Every call rides the dev auth bypass as the test's own account.
 */

import { expect } from "e2e";
import type { ScreenItem } from "../../libs/shared/ts/src/conversation/types";
import type { Account } from "./fixtures";
import { API_BASE_URL, sendMessage, type View } from "./harness";
import { psql } from "./postgres";
import {
  expectScreenOnlyGrew,
  type RenderedItem,
  recordScreen,
  settledScreen,
} from "./screen-timeline";

export const SCREEN_TURN_MS = 90_000;
export const CONVERSATION_URL = /\/c\/[0-9a-f-]{36}/;

/** A word no other conversation contains, so search and pins match exactly one item. */
export const screenMarker = (name: string) =>
  `${name}${Date.now().toString(36)}`;

export async function screenChatTurn(
  view: View,
  text: string,
  lastLine: string,
): Promise<RenderedItem[]> {
  await recordScreen(view);
  await view.app.open("/c");
  await sendMessage(view, text);
  await expect(view.browser).toHaveURL(CONVERSATION_URL, {
    timeout: SCREEN_TURN_MS,
  });
  const live = await settledScreen(view, lastLine, SCREEN_TURN_MS);
  await expectScreenOnlyGrew(view);
  return live;
}

async function api(
  account: Account,
  path: string,
  init: RequestInit = {},
): Promise<void> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: {
      "content-type": "application/json",
      ...account.headers,
      ...init.headers,
    },
  });
  if (!response.ok) {
    throw new Error(
      `${init.method ?? "GET"} ${path} failed (${response.status}): ${await response.text()}`,
    );
  }
}

/**
 * Ask before every call of `askFor` and before no other: per-tool asks on top of
 * "allow always", the way a user sets them in settings.
 */
export async function askBefore(
  account: Account,
  askFor: string[],
): Promise<void> {
  await api(account, "/approvals/preferences", {
    method: "PUT",
    body: JSON.stringify({
      mode: "always_allow",
      tool_overrides: Object.fromEntries(askFor.map((tool) => [tool, true])),
      never_auto_tools: [],
    }),
  });
}

export function conversationIdOf(url: string): string {
  const match = url.match(/\/c\/([0-9a-f-]{36})/);
  if (!match) throw new Error(`No conversation id in ${url}`);
  return match[1];
}

/**
 * Backdate the conversation's open approval past its expiry, so the worker's
 * conversation sweep (every minute) expires it as it would after hours unanswered.
 */
export type ServerItem = Pick<ScreenItem, "id" | "kind" | "seq">;

/** The screen the server computes for the conversation (its newest page), in seq order. */
export async function serverScreen(
  account: Account,
  conversationId: string,
): Promise<ServerItem[]> {
  const response = await fetch(
    `${API_BASE_URL}/conversations/${conversationId}`,
    { headers: account.headers },
  );
  if (!response.ok) {
    throw new Error(
      `GET conversation failed (${response.status}): ${await response.text()}`,
    );
  }
  const { items } = (await response.json()) as { items: ServerItem[] };
  return [...items].sort((a, b) => a.seq - b.seq);
}

/**
 * Send one message into each conversation through the API, as another device
 * would, and resolve once every one has answered it. A new id starts a conversation.
 */
export async function answerInEach(
  account: Account,
  ids: string[],
  label: string,
): Promise<void> {
  const replies = async (id: string) =>
    (await serverScreen(account, id)).filter((item) => item.kind === "reply")
      .length;
  const before = new Map<string, number>();
  await Promise.all(
    ids.map(async (id, n) => {
      before.set(
        id,
        (await conversationExists(account, id)) ? await replies(id) : 0,
      );
      await api(account, `/conversations/${id}/messages`, {
        method: "POST",
        body: JSON.stringify({
          message_id: crypto.randomUUID(),
          text: `${label} ${n} [[say:${label} answer ${n}.]]`,
        }),
      });
    }),
  );
  const deadline = Date.now() + 120_000;
  await Promise.all(
    ids.map(async (id) => {
      while ((await replies(id)) <= (before.get(id) ?? 0)) {
        if (Date.now() > deadline)
          throw new Error(`conversation ${id} never answered "${label}"`);
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    }),
  );
}

async function conversationExists(
  account: Account,
  id: string,
): Promise<boolean> {
  const response = await fetch(`${API_BASE_URL}/conversations/${id}`, {
    headers: account.headers,
  });
  return response.ok;
}

/**
 * Deliver an in-app notification through the dev seed. In chat, send_notification
 * folds into the reply it would duplicate, so the seed stands in.
 */
export async function seedInAppNotification(
  account: Account,
  title: string,
): Promise<void> {
  await api(account, "/dev/seed", {
    method: "POST",
    body: JSON.stringify({ email: account.email, notifications: [title] }),
  });
}

/** Whether a conversation's run has ended; its lock is free before this entry is logged. */
export function runEnded(conversationId: string): boolean {
  const finished = psql(
    `SELECT count(*) FROM conversation_entries
     WHERE conversation_id = :'conversation_id' AND kind = 'work_finished'`,
    { conversation_id: conversationId },
  );
  return Number(finished) > 0;
}

export function backdateApproval(conversationId: string): void {
  const updated = psql(
    `WITH backdated AS (
      UPDATE conversation_entries
      SET body = jsonb_set(body, '{expires_at}', to_jsonb(now() - interval '1 day'))
      WHERE conversation_id = :'conversation_id' AND kind = 'approval_requested'
      RETURNING 1)
    SELECT count(*) FROM backdated`,
    { conversation_id: conversationId },
  );
  if (Number(updated) === 0) {
    throw new Error("no approval_requested entry to backdate");
  }
}
