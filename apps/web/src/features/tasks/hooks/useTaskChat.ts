"use client";

import { useCallback } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useRouter } from "@/i18n/navigation";
import { useComposerStore } from "@/stores/composerStore";

/** Opens the chat about a task, made on first use, with your words already in the composer. */
export function useTaskChat() {
  const router = useRouter();
  return useCallback(
    async (task: { id: string }, text?: string) => {
      const { conversation_id } = await tasksApi.openChat(task.id);
      if (text) useComposerStore.getState().setPendingPrompt(text);
      router.push(`/c/${conversation_id}`);
    },
    [router],
  );
}
