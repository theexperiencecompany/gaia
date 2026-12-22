import type { SendMessageRequest } from "@gaia/shared/api/generated";
import {
  createConversationDelivery,
  createConversationFollower,
  createLiveConversationStore,
} from "@gaia/shared/conversation/live";
import { useQuery } from "@tanstack/react-query";
import { randomUUID } from "expo-crypto";
import { useEffect, useState } from "react";
import { AppState } from "react-native";
import { queryClient } from "@/lib/query-client";
import {
  ConversationEventsRefusedError,
  ConversationNotFoundError,
  chatApi,
} from "./chat-api";
import { chatKeys } from "./queries";
import type { Conversation } from "./types";

/** A message this device sent: the request it POSTs (resent unchanged on retry) and its UI state. */
export interface MobileSend {
  body: SendMessageRequest;
  sentAt: string;
  failed: boolean;
}

const store = createLiveConversationStore<MobileSend>();

export const { useLiveConversationStore, liveConversation } = store;

/** The live state of one conversation; the empty view for one not opened. */
export const useLiveConversation = (conversationId: string | null) =>
  useLiveConversationStore(store.selectLiveConversation(conversationId));

/** Write a conversation's title into the sidebar list, the one place the UI reads it from. */
function setConversationTitle(conversationId: string, title: string): void {
  queryClient.setQueryData<Conversation[]>(
    chatKeys.conversations(),
    (previous) =>
      previous?.map((conversation) =>
        conversation.id === conversationId
          ? { ...conversation, title }
          : conversation,
      ),
  );
}

const follower = createConversationFollower({
  subscribe: chatApi.subscribeToConversationEvents,
  isNotFound: (error) => error instanceof ConversationNotFoundError,
  statusOf: (error) =>
    error instanceof ConversationEventsRefusedError ? error.status : undefined,
  apply: (conversationId, frame) =>
    useLiveConversationStore.getState().applyFrames(conversationId, [frame]),
  retitle: setConversationTitle,
  prepare: async () => undefined,
  onInvalidFrame: (conversationId, error) =>
    console.warn("[conversation] unreadable frame:", conversationId, error),
  onReopen: (conversationId, gap) =>
    console.warn("[conversation] reopening from log:", conversationId, gap),
  onDrop: (conversationId, error) =>
    console.warn(
      "[conversation] events stream dropped:",
      conversationId,
      error,
    ),
});

/** Follow a conversation's events while anything holds it open; the returned release closes it. */
export const openConversation = follower.open;

const delivery = createConversationDelivery<MobileSend>({
  store,
  postSend: chatApi.sendConversationMessage,
  postRetry: chatApi.retryConversationMessage,
  newId: randomUUID,
  wake: follower.wake,
  // The phone keeps its sends in memory only.
  onSendsChanged: () => undefined,
});

function optimisticConversation(id: string): Conversation {
  const now = new Date().toISOString();
  return {
    id,
    title: "New chat",
    createdAt: now,
    updatedAt: now,
    isUnread: false,
    isStarred: false,
    awaitingApproval: false,
  };
}

/** Mint a conversation id and show it in the sidebar before its first message is accepted. */
function startConversation() {
  const id = randomUUID();
  const conversation = optimisticConversation(id);
  queryClient.setQueryData<Conversation[]>(
    chatKeys.conversations(),
    (previous) => (previous ? [conversation, ...previous] : [conversation]),
  );
  return { conversationId: id, saved: Promise.resolve() };
}

/** Drop a conversation whose first message was refused, from the live store and the sidebar. */
function abandonConversation(conversationId: string): void {
  useLiveConversationStore.getState().discard(conversationId);
  queryClient.setQueryData<Conversation[]>(
    chatKeys.conversations(),
    (previous) =>
      previous?.filter((conversation) => conversation.id !== conversationId),
  );
}

/**
 * Send a user message into a conversation, or a new one when it is null.
 * The bubble shows at once; the reply arrives on the conversation's events.
 */
export function sendMessage(
  conversationId: string | null,
  text: string,
): string {
  const { conversationId: target, delivered } = delivery.send(
    conversationId,
    () => ({
      body: {
        message_id: randomUUID(),
        text: text.trim(),
        reply_to_message: null,
        file_ids: [],
      },
      sentAt: new Date().toISOString(),
      failed: false,
    }),
    { start: startConversation, abandon: abandonConversation },
  );
  delivered.then(
    () => queryClient.invalidateQueries({ queryKey: chatKeys.conversations() }),
    (error: unknown) => console.warn("[chat] send failed:", error),
  );
  return target;
}

/** Resend a failed send as-is, or ask the server to answer a settled message again. */
export const retryMessage = delivery.retry;

export async function stopConversation(conversationId: string): Promise<void> {
  await chatApi.stopConversation(conversationId);
}

/** Follow the conversation's events while its screen is mounted and the app is in the foreground. */
export function useOpenConversation(conversationId: string | null): void {
  const [foreground, setForeground] = useState(
    AppState.currentState === "active",
  );
  useEffect(() => {
    const subscription = AppState.addEventListener("change", (state) =>
      setForeground(state === "active"),
    );
    return () => subscription.remove();
  }, []);
  useEffect(() => {
    if (!conversationId || !foreground) return;
    return openConversation(conversationId);
  }, [conversationId, foreground]);
}

/** Fetch the conversation's newest page and fold it into the live view. */
export function useConversationPageQuery(conversationId: string | null) {
  return useQuery({
    queryKey: chatKeys.page(conversationId ?? "none"),
    queryFn: async () => {
      const id = conversationId as string;
      const page = await chatApi.fetchConversationPage(id);
      useLiveConversationStore.getState().applyPage(id, page);
      return page.state.head;
    },
    enabled: !!conversationId,
    staleTime: 15_000,
    retry: 0,
  });
}
