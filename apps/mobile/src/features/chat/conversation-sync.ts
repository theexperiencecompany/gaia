import {
  type ConversationStorage,
  createConversationActions,
  createConversationSync,
} from "@gaia/shared/conversation/live";
import { useQuery } from "@tanstack/react-query";
import { chatApi } from "./chat-api";
import {
  liveStore,
  useConversationListStore,
  useLiveConversationStore,
} from "./chat-stores";

const FRESH_FOR_MS = 15_000;
/** The list pages a cold start shows. */
const FIRST_PAGES = [1, 2];

const list = () => useConversationListStore.getState();

/** The phone keeps its conversations in memory, so the list store is the storage. */
const storage: ConversationStorage = {
  getAll: async () => list().conversations,
  get: async (id) => list().conversations.find((record) => record.id === id),
  hasMessages: async (id) =>
    liveStore.liveConversation(id).view.items.length > 0,
  put: async (conversations) => list().upsertConversations(conversations),
  update: async (id, updates) => list().updateConversation(id, updates),
  remove: async (ids) => {
    for (const id of ids) {
      list().removeConversation(id);
      useLiveConversationStore.getState().discard(id);
    }
  },
};

export const conversationSync = createConversationSync({
  list,
  storage,
  fetchConversations: chatApi.fetchConversations,
  fetchChanged: chatApi.fetchChanged,
  markRead: chatApi.markRead,
  applyPages: (pages) =>
    useLiveConversationStore.getState().applyPages(
      pages.map((page) => ({
        ...page,
        saved: { items: [], head: 0, olderBefore: null, sends: {} },
      })),
    ),
});

export const conversationActions = createConversationActions({
  list,
  storage,
  star: chatApi.star,
  rename: chatApi.rename,
  markRead: chatApi.markRead,
  markUnread: chatApi.markUnread,
  remove: chatApi.remove,
});

/** A cold start lists the chats without their messages; after that only what changed is fetched. */
async function refresh(): Promise<null> {
  if (list().conversations.length > 0) {
    await conversationSync.syncAll();
    return null;
  }
  for (const page of FIRST_PAGES) {
    const { hasMore } = await conversationSync.loadPage(page);
    if (!hasMore) break;
  }
  return null;
}

/** Keep the chat list in step with the server while it is on screen. */
export const useConversationListSync = () =>
  useQuery({
    queryKey: ["chat", "list"],
    queryFn: refresh,
    staleTime: FRESH_FOR_MS,
  });

/** Bring a conversation up to date as it opens. */
export const useOpenedConversationSync = (conversationId: string | null) =>
  useQuery({
    queryKey: ["chat", "opened", conversationId],
    queryFn: async () => {
      await conversationSync.syncOpened(conversationId as string);
      return null;
    },
    enabled: conversationId !== null,
    staleTime: FRESH_FOR_MS,
    retry: 0,
  });
