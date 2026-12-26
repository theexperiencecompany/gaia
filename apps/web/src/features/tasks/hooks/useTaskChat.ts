"use client";

import { useCallback } from "react";

import { sendMessage } from "@/features/chat/live/sendMessage";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useRouter } from "@/i18n/navigation";

/** Opens the chat about a task, made on first use; words you sent from its page go into it. */
export function useTaskChat() {
  const router = useRouter();
  return useCallback(
    async (task: { id: string }, text?: string) => {
      const { conversation_id } = await tasksApi.openChat(task.id);
      if (text) void sendMessage(text, { conversationId: conversation_id });
      router.push(`/c/${conversation_id}`);
    },
    [router],
  );
}
