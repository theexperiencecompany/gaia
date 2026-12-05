/**
 * Server-side setup the screen flows need and the UI cannot reach: the dev
 * user's approval preferences, an approval's expiry, and reads of what the API
 * holds. Every call rides the dev auth bypass, so it acts as the dev user.
 */

import { execFileSync } from "node:child_process";
import type { ScreenItem } from "../../../libs/shared/ts/src/conversation/types";
import { API_BASE_URL } from "./harness";

const LOCAL_MONGO_URL = "mongodb://localhost:27017";

/**
 * The database the API under test reads: CI hands it over whole as E2E_MONGO_URI
 * (sim-stack.sh); a local run takes MONGO_DB_NAME, the variable the API reads and
 * `wt:env` sets per worktree.
 */
function mongoUri(): string {
  const { E2E_MONGO_URI, MONGO_DB_NAME } = process.env;
  if (E2E_MONGO_URI) return E2E_MONGO_URI;
  if (MONGO_DB_NAME) return `${LOCAL_MONGO_URL}/${MONGO_DB_NAME}`;
  throw new Error(
    "Cannot tell which Mongo database the API uses. In a worktree run `mise run wt:env` (it writes MONGO_DB_NAME); in the main checkout set MONGO_DB_NAME=GAIA (the API default); CI sets E2E_MONGO_URI.",
  );
}

async function api(path: string, init: RequestInit = {}): Promise<void> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...init.headers },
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
export async function askBefore(askFor: string[]): Promise<void> {
  await api("/approvals/preferences", {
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
  conversationId: string,
): Promise<ServerItem[]> {
  const response = await fetch(
    `${API_BASE_URL}/conversations/${conversationId}`,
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
  ids: string[],
  label: string,
): Promise<void> {
  const replies = async (id: string) =>
    (await serverScreen(id)).filter((item) => item.kind === "reply").length;
  const before = new Map<string, number>();
  for (const [n, id] of ids.entries()) {
    before.set(id, (await conversationExists(id)) ? await replies(id) : 0);
    await api(`/conversations/${id}/messages`, {
      method: "POST",
      body: JSON.stringify({
        message_id: crypto.randomUUID(),
        text: `${label} ${n} [[say:${label} answer ${n}.]]`,
      }),
    });
  }
  const deadline = Date.now() + 120_000;
  for (const id of ids) {
    while ((await replies(id)) <= (before.get(id) ?? 0)) {
      if (Date.now() > deadline)
        throw new Error(`conversation ${id} never answered "${label}"`);
      await new Promise((resolve) => setTimeout(resolve, 500));
    }
  }
}

async function conversationExists(id: string): Promise<boolean> {
  const response = await fetch(`${API_BASE_URL}/conversations/${id}`);
  return response.ok;
}

export function seedInAppNotification(email: string, title: string): void {
  // In chat, send_notification folds into the reply it would duplicate, so an
  // in-app notification is stored the way the delivery service stores one.
  const script = `
    const user = db.users.findOne({ email: ${JSON.stringify(email)} });
    if (!user) throw new Error("no dev user");
    const id = new UUID().toString().replace(/^UUID\\("|"\\)$/g, "");
    const now = new Date();
    const channels = [{ channel_type: "inapp", status: "delivered", delivered_at: now,
      error_message: null, retry_count: 0, skipped: false }];
    const content = { title: ${JSON.stringify(title)}, body: "e2e", actions: [] };
    db.notifications.insertOne({ id, user_id: String(user._id), status: "delivered",
      created_at: now, delivered_at: now, read_at: null, channels,
      original_request: { id, user_id: String(user._id), source: "workflow_completed",
        type: "info", priority: 3, content, metadata: {}, created_at: now,
        channels: [{ channel_type: "inapp", enabled: true, priority: 1, config: {} }],
        message_class: "routine" } });`;
  execFileSync("mongosh", [mongoUri(), "--quiet", "--eval", script]);
}

export function backdateApproval(conversationId: string): void {
  const script = `
    const r = db.conversation_entries.updateMany(
      { conversation_id: ${JSON.stringify(conversationId)}, kind: "approval_requested" },
      { $set: { expires_at: new Date(Date.now() - 24 * 3600 * 1000) } });
    if (r.matchedCount === 0) throw new Error("no approval_requested entry to backdate");`;
  execFileSync("mongosh", [mongoUri(), "--quiet", "--eval", script]);
}
