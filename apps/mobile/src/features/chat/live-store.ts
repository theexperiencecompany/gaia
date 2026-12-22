import type {
  RetryMessageRequest,
  SendMessageRequest,
} from "@gaia/shared/api/generated";
import { isConversationIdTaken, retryTarget } from "@gaia/shared/conversation";
import {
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

/** POST a queued send; a failure marks its bubble failed, and retry resends the same request. */
async function deliverSend(
  conversationId: string,
  messageId: string,
): Promise<void> {
  const send = liveConversation(conversationId).sends[messageId];
  if (!send)
    throw new Error(`No queued send ${messageId} in ${conversationId}`);
  const store = useLiveConversationStore.getState();
  store.setSendFailed(conversationId, messageId, false);
  try {
    await chatApi.sendConversationMessage(conversationId, send.body);
  } catch (error) {
    store.setSendFailed(conversationId, messageId, true);
    throw error;
  }
  follower.wake(conversationId);
}

/** Ask the server to answer one user message again, in that message's place. */
async function deliverRetry(
  conversationId: string,
  target: string,
): Promise<void> {
  const body: RetryMessageRequest = {
    message_id: randomUUID(),
    target,
  };
  await chatApi.retryConversationMessage(conversationId, body);
  follower.wake(conversationId);
}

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
function startConversation(): string {
  const id = randomUUID();
  const conversation = optimisticConversation(id);
  queryClient.setQueryData<Conversation[]>(
    chatKeys.conversations(),
    (previous) => (previous ? [conversation, ...previous] : [conversation]),
  );
  return id;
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

function queueAndDeliver(
  target: string,
  text: string,
  restartOnTaken: boolean,
): void {
  const messageId = randomUUID();
  const send: MobileSend = {
    body: {
      message_id: messageId,
      text,
      reply_to_message: null,
      file_ids: [],
    },
    sentAt: new Date().toISOString(),
    failed: false,
  };
  useLiveConversationStore.getState().queueSend(target, send);
  void (async () => {
    try {
      await deliverSend(target, messageId);
      void queryClient.invalidateQueries({
        queryKey: chatKeys.conversations(),
      });
    } catch (error) {
      if (restartOnTaken && isConversationIdTaken(error)) {
        abandonConversation(target);
        queueAndDeliver(startConversation(), text, false);
        return;
      }
      console.warn("[chat] send failed:", error);
    }
  })();
}

/**
 * Send a user message into a conversation, or a new one when it is null.
 * The bubble shows at once; the reply arrives on the conversation's events.
 */
export function sendMessage(
  conversationId: string | null,
  text: string,
): string {
  const target = conversationId ?? startConversation();
  queueAndDeliver(target, text.trim(), conversationId === null);
  return target;
}

/** Resend a failed send as-is, or ask the server to answer a settled message again. */
export async function retryMessage(
  conversationId: string,
  messageId: string,
): Promise<void> {
  const live = liveConversation(conversationId);
  if (live.sends[messageId]?.failed) {
    await deliverSend(conversationId, messageId);
    return;
  }
  const target = retryTarget(live.view, messageId);
  if (!target) return;
  await deliverRetry(conversationId, target);
}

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
