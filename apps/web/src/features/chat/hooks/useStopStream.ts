"use client";
import { useCallback } from "react";

import { stopConversation } from "@/features/chat/live/stopConversation";
import { useChatStore } from "@/stores/chatStore";

/** Stops the open conversation. */
export const useStopStream = () => {
  return useCallback(async () => {
    const conversationId = useChatStore.getState().activeConversationId;
    if (conversationId) await stopConversation(conversationId);
  }, []);
};
