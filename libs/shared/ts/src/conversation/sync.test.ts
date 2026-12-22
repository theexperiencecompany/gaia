import { describe, expect, it, vi } from "vitest";
import type { ConversationSummary } from "../api/generated";
import type { ConversationListState, ConversationRecord } from "./list.types";
import { createConversationSync } from "./sync";

const DAY_MS = 24 * 60 * 60 * 1000;
const WINDOW = 100;
const daysAgo = (days: number) => new Date(Date.now() - days * DAY_MS);

const local = (id: string, days: number): ConversationRecord => ({
  id,
  title: id,
  awaitingApproval: false,
  createdAt: daysAgo(days),
  updatedAt: daysAgo(days),
});

const listed = (record: ConversationRecord) =>
  ({
    conversation_id: record.id,
    awaiting_approval: false,
    createdAt: record.createdAt.toISOString(),
    updatedAt: record.updatedAt.toISOString(),
  }) as ConversationSummary;

/** Which chats a sync forgets, of those on the device, given the ones the server lists. */
async function forgotten(
  held: ConversationRecord[],
  remote: ConversationRecord[],
): Promise<string[]> {
  const removed: string[] = [];
  const sync = createConversationSync({
    list: () =>
      ({
        conversations: held,
        setConversationArtifacts: vi.fn(),
      }) as unknown as ConversationListState,
    storage: {
      getAll: async () => held,
      get: async () => undefined,
      hasMessages: async () => false,
      put: async () => undefined,
      update: async () => undefined,
      remove: async (ids) => {
        removed.push(...ids);
      },
    },
    fetchConversations: async () => ({
      conversations: remote.map(listed),
      total: remote.length,
      page: 1,
      limit: WINDOW,
      total_pages: 1,
    }),
    fetchChanged: async () => ({ conversations: [], missing: [] }),
    markRead: async () => undefined,
    applyPages: () => undefined,
  });
  await sync.syncAll();
  return removed;
}

describe("a sync of the newest conversations", () => {
  it("forgets a chat the server no longer lists", async () => {
    const kept = local("kept", 1);
    expect(await forgotten([kept, local("deleted", 2)], [kept])).toEqual([
      "deleted",
    ]);
  });

  it("keeps a chat older than the page it compared, which says nothing about it", async () => {
    const page = Array.from({ length: WINDOW }, (_, day) =>
      local(`c${day}`, day + 1),
    );
    const old = local("old", WINDOW + 50);
    const deleted = local("deleted", 5.5);

    expect(await forgotten([...page, old, deleted], page)).toEqual(["deleted"]);
  });
});
