// @vitest-environment jsdom
import type { ConversationSyncRow } from "@shared/api/generated";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { chatApi } from "@/features/chat/api/chatApi";
import { isConversationOpen } from "@/features/chat/live/connection";
import { db } from "@/lib/db/chatDb";
import { applySyncedConversations } from "@/services/syncService";
import { useChatStore } from "@/stores/chatStore";

vi.mock("@/features/chat/api/chatApi", () => ({
  chatApi: { markAsRead: vi.fn().mockResolvedValue(undefined) },
}));

vi.mock("@/features/chat/live/connection", () => ({
  applyConversationPages: vi.fn(),
  isConversationOpen: vi.fn(() => true),
}));

vi.mock("@/lib/db/chatDb", () => ({
  db: {
    putConversationsBulk: vi.fn(),
  },
}));

const AT = "2026-01-01T00:00:00Z";

/** A conversation the server marked unread because a notice landed in it. */
const noticedRow = (conversationId: string): ConversationSyncRow => ({
  conversation_id: conversationId,
  description: "Reminder",
  createdAt: AT,
  updatedAt: AT,
  items: [],
  state: { kind: "state", head: 0, display: "idle", work: [] },
  cursor: null,
  artifacts: [],
  awaiting_approval: false,
  has_older: false,
  is_system_generated: false,
  is_unread: true,
  source: null,
  starred: false,
  system_purpose: null,
  task_id: null,
  listed: true,
});

let hasFocus = true;

beforeEach(() => {
  hasFocus = true;
  vi.spyOn(document, "hasFocus").mockImplementation(() => hasFocus);
});

afterEach(() => {
  vi.clearAllMocks();
  useChatStore.getState().setActiveConversationId(null);
});

describe("a conversation the server marked unread", () => {
  it("lights the dot when the user is elsewhere", async () => {
    useChatStore.getState().setActiveConversationId("other");

    await applySyncedConversations([noticedRow("c1")]);

    expect(
      vi.mocked(db.putConversationsBulk).mock.calls[0][0][0].isUnread,
    ).toBe(true);
    expect(chatApi.markAsRead).not.toHaveBeenCalled();
  });

  it("is read at once when it is the conversation on screen", async () => {
    useChatStore.getState().setActiveConversationId("c1");

    await applySyncedConversations([noticedRow("c1")]);

    expect(
      vi.mocked(db.putConversationsBulk).mock.calls[0][0][0].isUnread,
    ).toBe(false);
    expect(chatApi.markAsRead).toHaveBeenCalledWith("c1");
  });

  it("stays unread once its view is left, as from Settings, though it was the last one opened", async () => {
    useChatStore.getState().setActiveConversationId("c1");
    vi.mocked(isConversationOpen).mockReturnValueOnce(false);

    await applySyncedConversations([noticedRow("c1")]);

    expect(
      vi.mocked(db.putConversationsBulk).mock.calls[0][0][0].isUnread,
    ).toBe(true);
    expect(chatApi.markAsRead).not.toHaveBeenCalled();
  });

  it("stays unread on screen while the user is in another window, so their phone can ring", async () => {
    useChatStore.getState().setActiveConversationId("c1");
    hasFocus = false;

    await applySyncedConversations([noticedRow("c1")]);

    expect(
      vi.mocked(db.putConversationsBulk).mock.calls[0][0][0].isUnread,
    ).toBe(true);
    expect(chatApi.markAsRead).not.toHaveBeenCalled();
  });
});
