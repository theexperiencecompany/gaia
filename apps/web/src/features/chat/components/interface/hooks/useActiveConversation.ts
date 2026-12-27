"use client";

import { useEffect } from "react";

import { useReportFirstChatOpened } from "@/features/onboarding/hooks/useReportFirstChatOpened";
import { conversationActions } from "@/services/syncService";
import { useChatStore } from "@/stores/chatStore";

/**
 * Points the chat store at the conversation this route is showing and marks it
 * read on open, reporting onboarding's first_chat_opened when it is the seeded one.
 */
export const useActiveConversation = (convoIdParam: string): void => {
  useReportFirstChatOpened(convoIdParam || null);

  useEffect(() => {
    conversationActions.open(convoIdParam || null).catch((error: unknown) => {
      console.error("[chat] failed to mark as read:", error);
    });

    return () => {
      useChatStore.getState().clearOptimisticMessage();
    };
  }, [convoIdParam]);
};
