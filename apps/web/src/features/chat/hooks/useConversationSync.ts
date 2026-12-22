"use client";
import { useEffect } from "react";

import { syncOpenedConversation } from "@/services/syncService";

/** Refresh a conversation's stored row and its newest messages on open. */
export const useConversationSync = (conversationId: string | null): void => {
  useEffect(() => {
    if (!conversationId) return;
    syncOpenedConversation(conversationId).catch((error: unknown) => {
      console.error("[useConversationSync] sync failed:", error);
    });
  }, [conversationId]);
};
