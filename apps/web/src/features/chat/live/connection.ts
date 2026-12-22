import type { ConversationPage } from "@shared/conversation";
import {
  createConversationDelivery,
  createConversationFollower,
  type SavedConversation,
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

const PERSIST_DEBOUNCE_MS = 400;

const persistTimers = new Map<string, ReturnType<typeof setTimeout>>();

function persistNow(conversationId: string): void {
  const timer = persistTimers.get(conversationId);
  if (timer) clearTimeout(timer);
  persistTimers.delete(conversationId);
  const { view, sends, olderBefore } = liveConversation(conversationId);
  db.putConversationLog({
    conversationId,
    items: [...view.items],
    head: view.screenHead,
    olderBefore,
    sends: { ...sends },
  }).catch((error: unknown) => {
    console.error("[conversation] failed to save the screen locally:", error);
  });
}

/** Save the conversation's screen, head and sends to IndexedDB, coalescing bursts of frames. */
export function persistConversation(
  conversationId: string,
  { immediately = false } = {},
): void {
  if (immediately) {
    persistNow(conversationId);
    return;
  }
  if (persistTimers.has(conversationId)) return;
  persistTimers.set(
    conversationId,
    setTimeout(() => persistNow(conversationId), PERSIST_DEBOUNCE_MS),
  );
}

async function savedConversation(
  conversationId: string,
): Promise<SavedConversation<LocalSend>> {
  const saved = await db.getConversationLog(conversationId);
  return {
    items: saved?.items ?? [],
    head: saved?.head ?? 0,
    olderBefore: saved?.olderBefore ?? null,
    sends: saved?.sends ?? {},
  };
}

async function restore(conversationId: string): Promise<void> {
  useLiveConversationStore
    .getState()
    .restore(conversationId, await savedConversation(conversationId));
}

/** Take pages of the server's screen into their conversations, over what this device saved of them, in one store write, and save the results. */
export async function applyConversationPages(
  pages: readonly { conversationId: string; page: ConversationPage }[],
): Promise<void> {
  const saved = await Promise.all(
    pages.map(async ({ conversationId, page }) => ({
      conversationId,
      page,
      saved: await savedConversation(conversationId),
    })),
  );
  useLiveConversationStore.getState().applyPages(saved);
  for (const { conversationId } of pages) {
    persistConversation(conversationId, { immediately: true });
  }
}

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

/** Puts this device's messages on the server in the order they were sent, saved so a reload can resend them. */
export const delivery = createConversationDelivery<LocalSend>({
  store: { useLiveConversationStore, liveConversation },
  postSend: chatApi.sendConversationMessage,
  postRetry: chatApi.retryConversationMessage,
  newId: uuidv4,
  wake: follower.wake,
  onSendsChanged: (conversationId) =>
    persistConversation(conversationId, { immediately: true }),
});
