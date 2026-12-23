import { afterEach, describe, expect, it, vi } from "vitest";
import { chatApi } from "@/features/chat/api/chatApi";
import { db, type IConversation } from "@/lib/db/chatDb";
import {
  applySyncedConversations,
  batchSyncConversations,
} from "@/services/syncService";

vi.mock("@/features/chat/api/chatApi", () => ({
  chatApi: { fetchConversations: vi.fn(), batchSyncConversations: vi.fn() },
}));

vi.mock("@/features/chat/live/connection", () => ({
  applyConversationPages: vi.fn(),
}));

vi.mock("@/lib/db/chatDb", () => ({
  db: {
    getAllConversations: vi.fn(),
    deleteConversationsAndLogsBulk: vi.fn(),
    putConversationsBulk: vi.fn(),
  },
}));

const LONG_AGO = new Date("2026-01-01T00:00:00Z");

const LISTED = {
  conversation_id: "listed",
  url: "https://app.test/c/listed",
  user_id: "u1",
  description: "listed",
  starred: false,
  is_system_generated: false,
  system_purpose: null,
  is_unread: false,
  source: null,
  awaiting_approval: false,
  createdAt: LONG_AGO.toISOString(),
  updatedAt: LONG_AGO.toISOString(),
};

function listing(conversations: (typeof LISTED)[]) {
  return {
    conversations,
    total: conversations.length,
    page: 1,
    limit: 50,
    total_pages: 1,
  };
}

function local(id: string, overrides: Partial<IConversation> = {}) {
  return {
    id,
    title: id,
    awaitingApproval: false,
    createdAt: LONG_AGO,
    updatedAt: LONG_AGO,
    ...overrides,
  } satisfies IConversation;
}

afterEach(() => {
  vi.clearAllMocks();
});

describe("syncing a task's chat", () => {
  it("keeps it locally although the server never lists it", async () => {
    vi.mocked(chatApi.fetchConversations).mockResolvedValue({
      conversations: [
        {
          conversation_id: "listed",
          url: "https://app.test/c/listed",
          user_id: "u1",
          description: "listed",
          starred: false,
          is_system_generated: false,
          system_purpose: null,
          is_unread: false,
          source: null,
          awaiting_approval: false,
          createdAt: LONG_AGO.toISOString(),
          updatedAt: LONG_AGO.toISOString(),
        },
      ],
      total: 1,
      page: 1,
      limit: 50,
      total_pages: 1,
    });
    vi.mocked(db.getAllConversations).mockResolvedValue([
      local("listed"),
      local("deleted-on-server"),
      local("task-chat", { taskId: "task-1", listed: false }),
    ]);

    await batchSyncConversations();

    expect(db.deleteConversationsAndLogsBulk).toHaveBeenCalledWith([
      "deleted-on-server",
    ]);
  });

  it("asks the server about every local task chat and drops the ones it no longer has", async () => {
    vi.mocked(chatApi.fetchConversations).mockResolvedValue(listing([]));
    vi.mocked(db.getAllConversations).mockResolvedValue([
      local("kept-task-chat", { taskId: "task-1", listed: false }),
      local("deleted-task-chat", { taskId: "task-2", listed: false }),
    ]);
    vi.mocked(chatApi.batchSyncConversations).mockResolvedValue({
      conversations: [],
      missing: ["deleted-task-chat"],
    });

    await batchSyncConversations();

    expect(chatApi.batchSyncConversations).toHaveBeenCalledWith(
      [
        {
          conversation_id: "kept-task-chat",
          last_updated: LONG_AGO.toISOString(),
        },
        {
          conversation_id: "deleted-task-chat",
          last_updated: LONG_AGO.toISOString(),
        },
      ],
      {},
    );
    expect(db.deleteConversationsAndLogsBulk).toHaveBeenCalledWith([
      "deleted-task-chat",
    ]);
  });

  it("stores which task the chat belongs to", async () => {
    await applySyncedConversations([
      {
        conversation_id: "task-chat",
        description: "Watch the deploy",
        items: [],
        state: { kind: "state", head: 0, display: "idle", work: [] },
        cursor: null,
        artifacts: [],
        awaiting_approval: false,
        has_older: false,
        task_id: "task-1",
        source: null,
        listed: false,
        starred: false,
        is_system_generated: false,
        system_purpose: null,
        is_unread: false,
        createdAt: LONG_AGO.toISOString(),
        updatedAt: null,
      },
    ]);

    expect(
      vi.mocked(db.putConversationsBulk).mock.calls[0][0][0],
    ).toMatchObject({
      id: "task-chat",
      title: "Watch the deploy",
      taskId: "task-1",
      listed: false,
    });
  });
});

describe("syncing a bot DM chat", () => {
  it("keeps it locally and asks only for what changed, although the server never lists it", async () => {
    vi.mocked(chatApi.fetchConversations).mockResolvedValue(listing([]));
    vi.mocked(db.getAllConversations).mockResolvedValue([
      local("whatsapp-dm", { source: "whatsapp", listed: false }),
      local("deleted-on-server"),
    ]);
    vi.mocked(chatApi.batchSyncConversations).mockResolvedValue({
      conversations: [],
      missing: [],
    });

    await batchSyncConversations();

    expect(db.deleteConversationsAndLogsBulk).toHaveBeenCalledWith([
      "deleted-on-server",
    ]);
    expect(chatApi.batchSyncConversations).toHaveBeenCalledWith(
      [
        {
          conversation_id: "whatsapp-dm",
          last_updated: LONG_AGO.toISOString(),
        },
      ],
      {},
    );
  });

  it("stores the source so the chat stays cached after it is opened", async () => {
    await applySyncedConversations([
      {
        conversation_id: "telegram-dm",
        description: "Telegram Chat",
        items: [],
        state: { kind: "state", head: 0, display: "idle", work: [] },
        cursor: null,
        artifacts: [],
        awaiting_approval: false,
        has_older: false,
        task_id: null,
        source: "telegram",
        listed: false,
        starred: false,
        is_system_generated: false,
        system_purpose: null,
        is_unread: false,
        createdAt: LONG_AGO.toISOString(),
        updatedAt: null,
      },
    ]);

    expect(
      vi.mocked(db.putConversationsBulk).mock.calls[0][0][0],
    ).toMatchObject({
      id: "telegram-dm",
      source: "telegram",
      listed: false,
    });
  });
});
