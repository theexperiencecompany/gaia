import {
  type ConversationStorage,
  createConversationActions,
  createConversationSync,
} from "@shared/conversation/live";
import { chatApi } from "@/features/chat/api/chatApi";
import {
  applyConversationPages,
  isConversationOpen,
} from "@/features/chat/live/connection";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import type { RequestOrigin } from "@/lib/api/typed.types";
import { db } from "@/lib/db/chatDb";
import { useChatStore } from "@/stores/chatStore";

/** The browser's copy of the conversations; its writes reach the chat store as database events. */
const storage: ConversationStorage = {
  getAll: () => db.getAllConversations(),
  get: (id) => db.getConversation(id),
  hasMessages: async (id) => {
    const live = useLiveConversationStore.getState().conversations[id];
    if (live && live.view.items.length > 0) return true;
    return ((await db.getConversationLog(id))?.items.length ?? 0) > 0;
  },
  put: (conversations) => db.putConversationsBulk(conversations),
  update: (id, updates) => db.updateConversationFields(id, updates),
  remove: (ids) => db.deleteConversationsAndLogsBulk(ids),
};

const list = () => useChatStore.getState();

const sync = createConversationSync<RequestOrigin>({
  list,
  storage,
  fetchConversations: (page, limit, origin) =>
    chatApi.fetchConversations(page, limit, origin),
  fetchChanged: (items, origin = {}) =>
    chatApi.batchSyncConversations(items, origin),
  markRead: (id) => chatApi.markAsRead(id),
  isVisible: (id) =>
    isConversationOpen(id) &&
    document.visibilityState === "visible" &&
    document.hasFocus(),
  applyPages: (pages) => applyConversationPages(pages),
});

export const {
  syncPushed: syncPushedConversations,
  syncOpened: syncOpenedConversation,
  applySynced: applySyncedConversations,
  loadPage: loadConversationPage,
  readOnReturn: readConversationOnReturn,
} = sync;

export const batchSyncConversations = async (
  origin?: RequestOrigin,
): Promise<void> => {
  try {
    await sync.syncAll(origin);
  } catch {
    // Ignore background sync errors to avoid impacting the UI
  }
};

/** Fetch one conversation whole, after a cancelled stream or a voice session left the local copy behind. */
export const syncSingleConversation = (conversationId: string): Promise<void> =>
  sync.refetch(conversationId).catch((error: unknown) => {
    console.error(
      `[SyncService] Failed to sync conversation ${conversationId}:`,
      error,
    );
  });

export const conversationActions = createConversationActions({
  list,
  storage,
  star: (id, starred) => chatApi.toggleStarConversation(id, starred),
  rename: (id, title) => chatApi.renameConversation(id, title),
  markRead: (id) => chatApi.markAsRead(id),
  markUnread: (id) => chatApi.markAsUnread(id),
  remove: (id) => chatApi.deleteConversation(id),
});
