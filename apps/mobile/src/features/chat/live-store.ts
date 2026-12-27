import { ApiError } from "@gaia/shared/api/apiError";
import { DISPLAY_STATE, FRAME_KIND } from "@gaia/shared/conversation";
import {
  createConversationDelivery,
  createConversationFollower,
} from "@gaia/shared/conversation/live";
import { SUBSCRIPTION_REQUIRED_CODE } from "@gaia/shared/types/subscription";
import { randomUUID } from "expo-crypto";
import { useEffect, useState } from "react";
import { AppState } from "react-native";
import { subscriptionStatusQuery } from "@/features/settings/settings-api";
import { queryClient } from "@/lib/query-client";
import { onPersonChange } from "@/lib/session";
import {
  ConversationEventsRefusedError,
  ConversationNotFoundError,
  chatApi,
} from "./chat-api";
import {
  chatPersistence,
  liveStore,
  type MobileSend,
  temporaryChats,
  useConversationListStore,
  useLiveConversationStore,
} from "./chat-stores";
import { conversationSync } from "./conversation-sync";
import { type TakenDraft, useDraftStore } from "./draft-store";

/** The live state of one conversation; the empty view for one not opened. */
export const useLiveConversation = (conversationId: string | null) =>
  useLiveConversationStore(liveStore.selectLiveConversation(conversationId));

/** Take a conversation's row again, which marks it read while it is on screen. */
const refreshShown = (conversationId: string) =>
  // A temporary chat has no row; opening it is what reads it.
  (temporaryChats.isTemporary(conversationId)
    ? chatApi.markRead(conversationId)
    : conversationSync.syncOpened(conversationId)
  ).catch((error: unknown) =>
    console.warn("[chat] could not mark a chat as read:", error),
  );

const follower = createConversationFollower({
  subscribe: chatApi.subscribeToConversationEvents,
  isNotFound: (error) => error instanceof ConversationNotFoundError,
  statusOf: (error) =>
    error instanceof ConversationEventsRefusedError ? error.status : undefined,
  apply: (conversationId, frame) => {
    const gap = useLiveConversationStore
      .getState()
      .applyFrames(conversationId, [frame]);
    chatPersistence.persist(conversationId);
    // A reply or an approval just landed: seen here, it must not ring this phone.
    if (
      frame.kind === FRAME_KIND.STATE &&
      frame.display !== DISPLAY_STATE.THINKING
    )
      void refreshShown(conversationId);
    return gap;
  },
  retitle: (conversationId, title) =>
    useConversationListStore
      .getState()
      .updateConversation(conversationId, { title, description: title }),
  prepare: async (conversationId) => {
    await chatPersistence.restore(conversationId);
    delivery
      .resendOutstanding(conversationId)
      .catch((error: unknown) => console.warn("[chat] resend failed:", error));
  },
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
  store: liveStore,
  postSend: async (conversationId, body) => {
    try {
      await chatApi.sendConversationMessage(conversationId, {
        ...body,
        temporary: temporaryChats.sendAs(conversationId),
      });
      temporaryChats.accepted(conversationId);
    } catch (error) {
      temporaryChats.refused(conversationId, error);
      throw error;
    }
  },
  postRetry: chatApi.retryConversationMessage,
  newId: randomUUID,
  wake: follower.wake,
  onSendsChanged: (conversationId) =>
    chatPersistence.persist(conversationId, { immediately: true }),
});

onPersonChange(delivery.reset);

/** Mint a conversation and show it as the open chat before its first message is accepted. */
function startConversation() {
  const conversationId = randomUUID();
  if (temporaryChats.begin(conversationId)) {
    useConversationListStore.getState().setActiveConversationId(conversationId);
    return { conversationId, saved: Promise.resolve() };
  }
  const now = new Date();
  const { upsertConversations, setActiveConversationId } =
    useConversationListStore.getState();
  upsertConversations([
    {
      id: conversationId,
      title: "New chat",
      awaitingApproval: false,
      createdAt: now,
      updatedAt: now,
    },
  ]);
  setActiveConversationId(conversationId);
  return { conversationId, saved: Promise.resolve() };
}

/** Drop a conversation whose first message was refused. */
function abandonConversation(conversationId: string): void {
  temporaryChats.abandon(conversationId);
  useLiveConversationStore.getState().discard(conversationId);
  useConversationListStore.getState().removeConversation(conversationId);
}

/** New chats GAIA has accepted no message in yet. */
const unaccepted = new Set<string>();

/** Whether GAIA refused a message because its sender has no Pro. */
const needsPro = (error: unknown): boolean =>
  error instanceof ApiError && error.code === SUBSCRIPTION_REQUIRED_CODE;

/** Take a refused message off the chat and give it back to the composer, so nothing written is lost. */
function returnToComposer(
  conversationId: string,
  messageId: string,
  message: TakenDraft,
): void {
  const { giveBack, moveToNewChat } = useDraftStore.getState();
  useLiveConversationStore.getState().withdrawSend(conversationId, messageId);
  giveBack(message, conversationId);
  const { sends } = liveStore.liveConversation(conversationId);
  // A new chat goes with its last message: one still on its way needs the chat it was sent in.
  if (unaccepted.has(conversationId) && Object.keys(sends).length === 0) {
    unaccepted.delete(conversationId);
    moveToNewChat(conversationId);
    abandonConversation(conversationId);
  } else chatPersistence.persist(conversationId, { immediately: true });
  void queryClient.invalidateQueries({
    queryKey: subscriptionStatusQuery.queryKey,
  });
}

/**
 * Send a user message into a conversation, or a new one when it is null.
 * The bubble shows at once; the reply arrives on the conversation's events.
 */
export function sendMessage(
  conversationId: string | null,
  message: TakenDraft,
): void {
  const { text, replyTo, attachments, tool } = message;
  const files = attachments.flatMap(({ uploaded }) => uploaded ?? []);
  const messageId = randomUUID();
  const { conversationId: target, delivered } = delivery.send(
    conversationId,
    () => ({
      body: {
        message_id: messageId,
        text,
        reply_to: replyTo?.id ?? null,
        reply_to_message: replyTo,
        file_ids: files.map(({ fileId }) => fileId),
        selected_tool: tool?.name ?? null,
        tool_category: tool?.category ?? null,
      },
      sentAt: new Date().toISOString(),
      files,
      failed: false,
    }),
    { start: startConversation, abandon: abandonConversation },
  );
  if (conversationId === null) unaccepted.add(target);
  delivered.then(
    () => {
      unaccepted.delete(target);
      return temporaryChats.isTemporary(target)
        ? undefined
        : conversationSync.syncPushed([target]);
    },
    (error: unknown) => {
      if (needsPro(error)) returnToComposer(target, messageId, message);
      else console.warn("[chat] send failed:", error);
    },
  );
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
    const subscription = AppState.addEventListener("change", (state) => {
      setForeground(state === "active");
      if (state === "active" && conversationId)
        void refreshShown(conversationId);
    });
    return () => subscription.remove();
  }, [conversationId]);
  useEffect(() => {
    if (!conversationId || !foreground) return;
    return openConversation(conversationId);
  }, [conversationId, foreground]);
}
