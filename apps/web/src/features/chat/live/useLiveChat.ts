import type { ToolProgress } from "@shared/api/generated";
import {
  isAnswering,
  withoutFinishedCall,
} from "@shared/cards/thread/live-steps";
import {
  DISPLAY_STATE,
  DISPLAY_STATUS_TEXT,
  type DisplayState,
  type ScreenRow,
  screenRows,
  sendingLoadingRow,
} from "@shared/conversation";
import { useEffect, useMemo } from "react";
import { useChatStore } from "@/stores/chatStore";
import { getRandomThinkingMessage } from "@/utils/playfulThinking";
import { openConversation } from "./connection";
import {
  useLiveConversation,
  useLiveConversationStore,
} from "./liveConversationStore";

/** Follow the conversation's events while the component that shows it is mounted. */
export function useOpenConversation(conversationId: string | null): void {
  useEffect(() => {
    if (!conversationId) return;
    return openConversation(conversationId);
  }, [conversationId]);
}

/** The rows of the conversation's screen, in the server's order. */
export function useScreenRows(conversationId: string | null): ScreenRow[] {
  const { view } = useLiveConversation(conversationId);
  return useMemo(() => screenRows(view), [view]);
}

/** What the server says GAIA is doing in this conversation; idle for one not open here. */
export function useConversationDisplay(
  conversationId: string | null,
): DisplayState {
  return useLiveConversationStore((state) =>
    conversationId
      ? (state.conversations[conversationId]?.view.display ??
        DISPLAY_STATE.IDLE)
      : DISPLAY_STATE.IDLE,
  );
}

export interface LiveLoading {
  isLoading: boolean;
  /** The answer is being written, and no tool runs beside it. */
  isAnswering: boolean;
  loadingText: string;
  /** The tool line the server states for what streams now. */
  progress?: ToolProgress;
}

/** The loading row of a conversation: shown whenever GAIA owes the user something. */
export function useLiveLoading(conversationId: string | null): LiveLoading {
  const { view, sends } = useLiveConversation(conversationId);
  const row = withoutFinishedCall(sendingLoadingRow(view, sends), view);
  const { status } = row;
  // One playful line per thinking phase, not a new one per frame.
  const thinkingText = useMemo(
    () => (status === DISPLAY_STATE.THINKING ? getRandomThinkingMessage() : ""),
    [status],
  );
  if (row.visible) {
    return {
      isLoading: true,
      isAnswering: isAnswering(view),
      loadingText:
        row.progress?.message ??
        (status === DISPLAY_STATE.THINKING
          ? thinkingText
          : DISPLAY_STATUS_TEXT[status]),
      progress: row.progress ?? undefined,
    };
  }
  return { isLoading: false, isAnswering: false, loadingText: "" };
}

/** Whether a reply is streaming into the conversation on screen. */
export function useActiveReplyStreaming(): boolean {
  const conversationId = useChatStore((state) => state.activeConversationId);
  return useLiveConversationStore((state) =>
    conversationId
      ? (state.conversations[conversationId]?.view.drafts.length ?? 0) > 0
      : false,
  );
}

/** The loading row of the conversation on screen. */
export function useActiveLiveLoading(): LiveLoading {
  return useLiveLoading(useChatStore((state) => state.activeConversationId));
}
