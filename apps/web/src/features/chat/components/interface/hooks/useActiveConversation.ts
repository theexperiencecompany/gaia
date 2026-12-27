"use client";

import { useEffect } from "react";
import { temporaryChats } from "@/features/chat/live/temporaryChat";
import { useReportFirstChatOpened } from "@/features/onboarding/hooks/useReportFirstChatOpened";
import { conversationActions } from "@/services/syncService";
import { useChatStore } from "@/stores/chatStore";
import {
  useDiscoveredConversationId,
  useVoiceModeActive,
} from "@/stores/voiceModeStore";

/**
 * Points the chat store at the conversation this route is showing and marks it
 * read on open, reporting onboarding's first_chat_opened when it is the seeded one.
 *
 * During a new voice session (no URL param) it uses the voice store's
 * provisional UUID, so this parent effect cannot overwrite VoiceSessionInner's
 * id with null.
 */
export const useActiveConversation = (convoIdParam: string): void => {
  const voiceModeActive = useVoiceModeActive();
  const storeDiscoveredId = useDiscoveredConversationId();
  const setActiveConversationId = useChatStore(
    (state) => state.setActiveConversationId,
  );
  useReportFirstChatOpened(convoIdParam || null);

  useEffect(() => {
    if (voiceModeActive && !convoIdParam && storeDiscoveredId) {
      setActiveConversationId(storeDiscoveredId);
    } else {
      if (convoIdParam) temporaryChats.end();
      // Under /c the temporary chat still going comes back, after a reload or another page.
      const opened =
        convoIdParam ||
        temporaryChats.useTemporaryChatStore.getState().chat?.id ||
        null;
      conversationActions.open(opened).catch((error: unknown) => {
        console.error("[chat] failed to mark as read:", error);
      });
    }

    return () => {
      useChatStore.getState().clearOptimisticMessage();
    };
  }, [
    convoIdParam,
    setActiveConversationId,
    voiceModeActive,
    storeDiscoveredId,
  ]);
};
