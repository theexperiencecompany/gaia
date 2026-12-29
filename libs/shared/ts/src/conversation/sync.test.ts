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
    isVisible: () => true,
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

/** A sync on a device showing c1, whose stored copy is unread. */
function showingUnread(isVisible: () => boolean) {
  const markRead = vi.fn(async () => undefined);
  const stored = new Map([["c1", { ...local("c1", 1), isUnread: true }]]);
  const sync = createConversationSync({
    list: () =>
      ({
        conversations: [...stored.values()],
        activeConversationId: "c1",
        setConversationArtifacts: vi.fn(),
      }) as unknown as ConversationListState,
    storage: {
      getAll: async () => [...stored.values()],
      get: async (id) => stored.get(id),
      hasMessages: async () => true,
      put: async (records) => {
        for (const record of records)
          stored.set(record.id, { ...record, isUnread: !!record.isUnread });
      },
      update: async (id, updates) => {
        const record = stored.get(id);
        if (record)
          stored.set(id, {
            ...record,
            isUnread: updates.isUnread ?? record.isUnread,
          });
      },
      remove: async () => undefined,
    },
    fetchConversations: vi.fn(),
    fetchChanged: vi.fn(),
    markRead,
    isVisible,
    applyPages: () => undefined,
  });
  return { sync, markRead, isUnread: () => stored.get("c1")?.isUnread };
}

describe("the conversation on screen", () => {
  it("stays unread while nobody can be looking, and is read when they return", async () => {
    let visible = false;
    const device = showingUnread(() => visible);

    await device.sync.readOnReturn();
    expect(device.isUnread()).toBe(true);
    expect(device.markRead).not.toHaveBeenCalled();

    visible = true;
    await device.sync.readOnReturn();
    expect(device.isUnread()).toBe(false);
    expect(device.markRead.mock.calls).toEqual([["c1"]]);

    await device.sync.readOnReturn();
    expect(device.markRead).toHaveBeenCalledTimes(1);
  });

  it("is read on the next return when the server missed the first", async () => {
    const device = showingUnread(() => true);
    device.markRead.mockRejectedValueOnce(new Error("offline"));

    await expect(device.sync.readOnReturn()).rejects.toThrow("offline");
    expect(device.isUnread()).toBe(true);

    await device.sync.readOnReturn();
    expect(device.isUnread()).toBe(false);
  });
});

describe("concurrent syncAll coalescing", () => {
  it("shares one in-flight fetchConversations request across overlapping syncAll calls", async () => {
    let resolveList:
      | ((value: {
          conversations: [];
          total: number;
          page: number;
          limit: number;
          total_pages: number;
        }) => void)
      | undefined;
    const fetchConversations = vi.fn(
      () =>
        new Promise<{
          conversations: [];
          total: number;
          page: number;
          limit: number;
          total_pages: number;
        }>((resolve) => {
          resolveList = resolve;
        }),
    );
    const sync = createConversationSync({
      list: () => ({
        conversations: [],
        activeConversationId: null,
        setConversationArtifacts: () => undefined,
      }),
      storage: {
        getAll: async () => [],
        get: async () => undefined,
        hasMessages: async () => false,
        put: async () => undefined,
        update: async () => undefined,
        remove: async () => undefined,
      },
      fetchConversations,
      fetchChanged: vi.fn(),
      markRead: vi.fn(),
      isVisible: () => true,
      applyPages: () => undefined,
    });

    const first = sync.syncAll();
    const second = sync.syncAll();
    expect(fetchConversations).toHaveBeenCalledTimes(1);

    resolveList?.({
      conversations: [],
      total: 0,
      page: 1,
      limit: 100,
      total_pages: 0,
    });
    await Promise.all([first, second]);
  });
});
