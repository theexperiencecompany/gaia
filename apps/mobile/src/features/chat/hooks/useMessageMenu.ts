import type { MessageRef } from "@gaia/shared/conversation";
import { replyQuote } from "@gaia/shared/conversation";
import * as Clipboard from "expo-clipboard";
import { toast } from "sonner-native";
import { showActions } from "@/components/card-kit/show-actions";
import { chatApi } from "@/features/chat/chat-api";
import {
  useConversationListStore,
  useTemporaryChatStore,
} from "@/features/chat/chat-stores";
import { conversationSync } from "@/features/chat/conversation-sync";
import { useDraftStore } from "@/features/chat/draft-store";
import { haptics } from "@/ui/haptics";

export interface HeldMessage extends MessageRef {
  isPinned: boolean;
  /** Given when the server can answer it again. */
  onRetry?: () => void;
}

async function togglePin({ id, isPinned }: HeldMessage): Promise<void> {
  const conversationId =
    useConversationListStore.getState().activeConversationId;
  if (!conversationId) return;
  try {
    await chatApi.pin(conversationId, id, !isPinned);
    toast.success(isPinned ? "Message unpinned" : "Message pinned");
    await conversationSync.refetch(conversationId);
  } catch {
    toast.error("Couldn't pin this message");
  }
}

function rate(id: string, isPositive: boolean): void {
  chatApi.rate(id, isPositive).then(
    () => toast.success("Thanks for your feedback!"),
    () => toast.error("Couldn't send your feedback"),
  );
}

/** What holding a message offers: the web's row of buttons under it. */
export function useMessageMenu(onReply: () => void) {
  const setReplyTo = useDraftStore((state) => state.setReplyTo);
  // A temporary chat has no pins to keep, and nothing of it is rated.
  const isKept = useTemporaryChatStore((state) => state.chat === null);
  return (message: HeldMessage) => {
    haptics.medium();
    const { id, text, role, isPinned, onRetry } = message;
    showActions(
      [
        {
          id: "reply",
          label: "Reply",
          onPress: () => {
            setReplyTo(replyQuote(message));
            onReply();
          },
        },
        {
          id: "copy",
          label: "Copy",
          onPress: () => void Clipboard.setStringAsync(text),
        },
        ...(isKept
          ? [
              {
                id: "pin",
                label: isPinned ? "Unpin" : "Pin",
                onPress: () => void togglePin(message),
              },
            ]
          : []),
        ...(isKept && role === "assistant"
          ? [
              {
                id: "good",
                label: "Good response",
                onPress: () => rate(id, true),
              },
              {
                id: "bad",
                label: "Bad response",
                onPress: () => rate(id, false),
              },
            ]
          : []),
        ...(onRetry
          ? [{ id: "retry", label: "Try again", onPress: onRetry }]
          : []),
      ],
      () => undefined,
    );
  };
}
