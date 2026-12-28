import {
  type ConversationStorage,
  createConversationActions,
  createConversationSync,
} from "@gaia/shared/conversation/live";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { AppState } from "react-native";
import { ApiError } from "@/lib/api";
import { chatApi } from "./chat-api";
import { chatDb } from "./chat-db";
import {
  chatPersistence,
  liveStore,
  temporaryChats,
  useConversationListStore,
  useLiveConversationStore,
} from "./chat-stores";
import { dropDrafts } from "./draft-store";

const FRESH_FOR_MS = 15_000;
/** As many chats as one sync compares, so the first sync finds nothing it has not listed. */
const PAGE_SIZE = 100;

const list = () => useConversationListStore.getState();

/** The list store is the storage: it starts from the phone's copy and writes every change back. */
const storage: ConversationStorage = {
  getAll: async () => list().conversations,
  get: async (id) => list().conversations.find((record) => record.id === id),
  hasMessages: async (id) =>
    liveStore.liveConversation(id).view.items.length > 0 ||
    ((await chatDb.screen(id))?.items.length ?? 0) > 0,
  put: async (conversations) => list().upsertConversations(conversations),
  update: async (id, updates) => list().updateConversation(id, updates),
  remove: async (ids) => {
    for (const id of ids) {
      list().removeConversation(id);
      useLiveConversationStore.getState().discard(id);
    }
    // Only here is a chat gone for good: the list drops one before the server agreed.
    dropDrafts(ids);
  },
};

export const conversationSync = createConversationSync({
  list,
  storage,
  fetchConversations: chatApi.fetchConversations,
  fetchChanged: chatApi.fetchChanged,
  markRead: chatApi.markRead,
  isVisible: () => AppState.currentState === "active",
  applyPages: chatPersistence.applyPages,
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

const HTTP_PAYMENT_REQUIRED = 402;

/** The chat list: its pages as they are scrolled to, and what changed since, while it is on screen. */
export function useConversationListSync() {
  const pages = useInfiniteQuery({
    queryKey: ["chat", "pages"],
    queryFn: ({ pageParam }) => conversationSync.loadPage(pageParam, PAGE_SIZE),
    initialPageParam: 1,
    getNextPageParam: ({ hasMore }, _all, page) =>
      hasMore ? page + 1 : undefined,
    staleTime: Number.POSITIVE_INFINITY,
  });
  const changes = useQuery({
    queryKey: ["chat", "changes"],
    queryFn: async () => {
      await conversationSync.syncAll();
      return null;
    },
    enabled: pages.isSuccess,
    staleTime: FRESH_FOR_MS,
    refetchOnWindowFocus: true,
  });
  const [isRefreshing, setIsRefreshing] = useState(false);

  const refresh = () => {
    setIsRefreshing(true);
    void (pages.isSuccess ? changes : pages)
      .refetch()
      .finally(() => setIsRefreshing(false));
  };
  const loadMore = () => {
    if (pages.hasNextPage && !pages.isFetching) void pages.fetchNextPage();
  };

  return {
    isLoading: pages.isLoading,
    error: pages.error,
    /** Their plan does not open the chats: not a failure. */
    isRefused:
      pages.error instanceof ApiError &&
      pages.error.status === HTTP_PAYMENT_REQUIRED,
    isRefreshing,
    refresh,
    loadMore,
  };
}

/** Bring a conversation up to date as it opens. */
export const useOpenedConversationSync = (conversationId: string | null) =>
  useQuery({
    queryKey: ["chat", "opened", conversationId],
    queryFn: async () => {
      await conversationSync.syncOpened(conversationId as string);
      return null;
    },
    enabled:
      conversationId !== null && !temporaryChats.isTemporary(conversationId),
    staleTime: FRESH_FOR_MS,
    retry: 0,
  });
