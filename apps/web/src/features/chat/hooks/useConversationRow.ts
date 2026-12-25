import { type ConversationView, SCREEN_ITEM_KIND } from "@shared/conversation";
import { useMemo } from "react";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import type { IConversation } from "@/lib/db/chatDb";
import { useChatStore } from "@/stores/chatStore";

const MESSAGE_KINDS: ReadonlySet<string> = new Set([
  SCREEN_ITEM_KIND.USER,
  SCREEN_ITEM_KIND.REPLY,
  SCREEN_ITEM_KIND.NOTICE,
]);

/** The messages this device holds of a conversation's screen. */
const messageCount = (view: ConversationView | undefined): number =>
  view?.items.filter((item) => MESSAGE_KINDS.has(item.kind)).length ?? 0;

const toConversationRow = (conv: IConversation, messageCount: number) => ({
  conversation_id: conv.id,
  description: conv.description || conv.title,
  title: conv.title,
  starred: conv.starred,
  is_system_generated: conv.isSystemGenerated,
  system_purpose: conv.systemPurpose,
  is_unread: conv.isUnread,
  awaiting_approval: conv.awaitingApproval ?? false,
  task_id: conv.taskId ?? null,
  user_id: conv.userId,
  created_at: conv.createdAt.toISOString(),
  updated_at: conv.updatedAt.toISOString(),
  createdAt: conv.createdAt,
  updatedAt: conv.updatedAt,
  messageCount,
});

type ConversationRow = ReturnType<typeof toConversationRow>;

/** One conversation by id, listed or not: a task's chat included. */
export const useConversationRow = (
  conversationId: string | undefined,
): ConversationRow | undefined => {
  const conversation = useChatStore((state) =>
    state.conversations.find((conv) => conv.id === conversationId),
  );
  const count = useLiveConversationStore((state) =>
    conversationId
      ? messageCount(state.conversations[conversationId]?.view)
      : 0,
  );

  return useMemo(
    () => (conversation ? toConversationRow(conversation, count) : undefined),
    [conversation, count],
  );
};
