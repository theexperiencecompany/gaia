import { rowShows, screenRows } from "@shared/conversation";
import { useRouter } from "next/navigation";
import { useRef } from "react";

import { SystemPurpose } from "@/features/chat/api/chatApi";
import { useLiveConversationStore } from "@/features/chat/live/liveConversationStore";
import { useActiveChatRouteId } from "@/features/chat/utils/chatNavigation";
import { useChatStore } from "@/stores/chatStore";

interface UseChatLayoutReturn {
  hasMessages: boolean;
  chatRef: React.RefObject<HTMLDivElement | null>;
  inputRef: React.RefObject<HTMLTextAreaElement | null>;
  fileUploadRef: React.RefObject<{
    attachFiles: (files: File[]) => Promise<void>;
  } | null>;
  router: ReturnType<typeof useRouter>;
  convoIdParam: string;
}

export const useChatLayout = (): UseChatLayoutReturn => {
  const router = useRouter();
  const convoIdParam = useActiveChatRouteId() ?? "";
  const activeConversationId = useChatStore(
    (state) => state.activeConversationId,
  );
  const alwaysShowsGaia = useChatStore((state) => {
    const conv = state.conversations.find((c) => c.id === convoIdParam);
    return (
      conv?.isSystemGenerated === true &&
      conv.systemPurpose === SystemPurpose.EMAIL_PROCESSING
    );
  });

  const hasPendingOptimistic = useChatStore(
    (state) =>
      state.optimisticMessage !== null &&
      !state.activeConversationId &&
      state.optimisticMessage.conversationId === null,
  );

  // Narrow boolean selector: once a chat has any visible row, streaming tokens
  // keep returning `true` so MainChat/Composer never re-render per SSE frame.
  const hasLiveMessages = useLiveConversationStore((state) => {
    if (!activeConversationId) return false;
    const live = state.conversations[activeConversationId];
    if (!live) return false;
    if (Object.keys(live.sends).length > 0) return true;
    const rows = screenRows(live.view);
    return rows.some((row) => rowShows(row, alwaysShowsGaia));
  });
  const hasMessages = hasPendingOptimistic || hasLiveMessages;

  const chatRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const fileUploadRef = useRef<{
    attachFiles: (files: File[]) => Promise<void>;
  } | null>(null);

  return {
    hasMessages,
    chatRef,
    inputRef,
    fileUploadRef,
    router,
    convoIdParam,
  };
};
