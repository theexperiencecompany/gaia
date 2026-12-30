"use client";
import { useEffect } from "react";

import { syncOpenedConversation } from "@/services/syncService";

const OPEN_SYNC_COOLDOWN_MS = 20_000;
const lastSyncedAt = new Map<string, number>();

/** Refresh a conversation's stored row and its newest messages on open (debounced per chat). */
export const useConversationSync = (conversationId: string | null): void => {
  useEffect(() => {
    if (!conversationId) return;
    const now = Date.now();
    const prev = lastSyncedAt.get(conversationId) ?? 0;
    if (now - prev < OPEN_SYNC_COOLDOWN_MS) return;
    lastSyncedAt.set(conversationId, now);
    syncOpenedConversation(conversationId).catch((error: unknown) => {
      lastSyncedAt.delete(conversationId);
      console.error("[useConversationSync] sync failed:", error);
    });
  }, [conversationId]);
};
