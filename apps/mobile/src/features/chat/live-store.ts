import type { FileData, ReplyToMessageData } from "@gaia/shared/api/generated";
import {
  createConversationDelivery,
  createConversationFollower,
} from "@gaia/shared/conversation/live";
import { randomUUID } from "expo-crypto";
import { useEffect, useState } from "react";
import { AppState } from "react-native";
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
  useConversationListStore,
  useLiveConversationStore,
} from "./chat-stores";
import { conversationSync } from "./conversation-sync";
import type { ChosenTool } from "./draft-store";

/** The live state of one conversation; the empty view for one not opened. */
export const useLiveConversation = (conversationId: string | null) =>
  useLiveConversationStore(liveStore.selectLiveConversation(conversationId));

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
  postSend: chatApi.sendConversationMessage,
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
  useLiveConversationStore.getState().discard(conversationId);
  useConversationListStore.getState().removeConversation(conversationId);
}

interface OutgoingMessage {
  text: string;
  replyTo: ReplyToMessageData | null;
  files: readonly FileData[];
  tool: ChosenTool | null;
}

/**
 * Send a user message into a conversation, or a new one when it is null.
 * The bubble shows at once; the reply arrives on the conversation's events.
 */
export function sendMessage(
  conversationId: string | null,
  { text, replyTo, files, tool }: OutgoingMessage,
): void {
  const { conversationId: target, delivered } = delivery.send(
    conversationId,
    () => ({
      body: {
        message_id: randomUUID(),
        text: text.trim(),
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
  delivered.then(
    () => conversationSync.syncPushed([target]),
    (error: unknown) => console.warn("[chat] send failed:", error),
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
