import {
  createConversationDelivery,
  createConversationFollower,
  createConversationPersistence,
} from "@shared/conversation/live";
import { v4 as uuidv4 } from "uuid";
import {
  ConversationEventsRefusedError,
  ConversationNotFoundError,
  chatApi,
} from "@/features/chat/api/chatApi";
import { db } from "@/lib/db/chatDb";
import { streamLog, streamLogError } from "@/lib/streamLogger";
import {
  type LocalSend,
  liveConversation,
  useLiveConversationStore,
} from "./liveConversationStore";
import { temporaryChats } from "./temporaryChat";

const {
  persist: persistConversation,
  restore,
  applyPages: applyConversationPages,
} = createConversationPersistence<LocalSend>({
  store: { useLiveConversationStore, liveConversation },
  read: (conversationId) => db.getConversationLog(conversationId),
  write: async (conversationId, saved) => {
    if (temporaryChats.isTemporary(conversationId)) return;
    await db.putConversationLog({
      conversationId,
      items: [...saved.items],
      head: saved.head,
      olderBefore: saved.olderBefore,
      sends: { ...saved.sends },
    });
  },
  onError: (error) =>
    console.error("[conversation] failed to save the screen locally:", error),
});

export { applyConversationPages, persistConversation };

// The sidebar and the header read the title from the conversation list, which this update feeds.
function retitle(conversationId: string, description: string): void {
  db.updateConversationFields(conversationId, {
    description,
    title: description,
  }).catch((error: unknown) => {
    console.error("[conversation] failed to save the title:", error);
  });
}

const follower = createConversationFollower({
  subscribe: chatApi.subscribeToConversationEvents,
  isNotFound: (error) => error instanceof ConversationNotFoundError,
  statusOf: (error) =>
    error instanceof ConversationEventsRefusedError ? error.status : undefined,
  apply: (conversationId, frame) => {
    const gap = useLiveConversationStore
      .getState()
      .applyFrames(conversationId, [frame]);
    persistConversation(conversationId);
    return gap;
  },
  retitle,
  prepare: async (conversationId) => {
    await restore(conversationId);
    delivery.resendOutstanding(conversationId).catch((error: unknown) => {
      console.error("[sendMessage] resend failed:", error);
    });
  },
  initialAfter: (conversationId) => {
    const entry =
      useLiveConversationStore.getState().conversations[conversationId];
    return entry && entry.view.items.length > 0 && entry.view.head > 0
      ? entry.view.head
      : null;
  },
  onInvalidFrame: (conversationId, error) => {
    streamLogError("sse", "conversation-frame-invalid", {
      conversationId,
      detail: { ...error },
    });
    console.error("[conversation] unreadable frame:", error);
  },
  onReopen: (conversationId, gap) => {
    streamLog("sse", "conversation-reopen-on-gap", {
      conversationId,
      detail: {
        status: gap.status,
        at: gap.status === "index_gap" ? gap.expected : undefined,
      },
    });
  },
  onDrop: (_conversationId, error) => {
    console.error("[conversation] events stream dropped:", error);
  },
});

/** Follow a conversation's events while anything holds it open; the returned release closes it. */
export const openConversation = follower.open;

/** Whether a view shows the conversation now; the store keeps the last one chosen after its view is left. */
export const isConversationOpen = follower.isOpen;

/** Puts this device's messages on the server in the order they were sent, saved so a reload can resend them. */
export const delivery = createConversationDelivery<LocalSend>({
  store: { useLiveConversationStore, liveConversation },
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
  newId: uuidv4,
  wake: follower.wake,
  onSendsChanged: (conversationId) =>
    persistConversation(conversationId, { immediately: true }),
});
