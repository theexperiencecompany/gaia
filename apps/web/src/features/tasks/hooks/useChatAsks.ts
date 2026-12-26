"use client";

import { DISPLAY_STATE } from "@shared/conversation";
import { useEffect, useMemo } from "react";

import { useConversationRow } from "@/features/chat/hooks/useConversationRow";
import { useLiveConversation } from "@/features/chat/live/liveConversationStore";
import { useTask } from "@/features/tasks/hooks/useTasks";
import { chatAsksOf } from "@/features/tasks/model/chatAsks";
import { lastAskedAt } from "@/features/tasks/model/chatRuns";
import { useGivenAnswersStore } from "@/features/tasks/stores/givenAnswersStore";

/** What GAIA asked in a task's chat, where the chat shows each; unset in a chat that belongs to no task. */
export function useChatAsks(conversationId: string | null) {
  const taskId = useConversationRow(conversationId ?? undefined)?.task_id;
  const { task, readAt, refetch } = useTask(taskId ?? undefined);
  const given = useGivenAnswersStore(({ byTask }) =>
    taskId ? byTask[taskId] : undefined,
  );
  const { items, display } = useLiveConversation(conversationId).view;
  const isWorking =
    display !== DISPLAY_STATE.IDLE &&
    display !== DISPLAY_STATE.AWAITING_APPROVAL;
  const askedAt = useMemo(() => lastAskedAt(items), [items]);
  // The chat hears of it first: a run says nothing of its task until it ends.
  useEffect(() => {
    if (taskId && askedAt) void refetch({ cancelRefetch: false });
  }, [taskId, askedAt, refetch]);
  return useMemo(
    () =>
      taskId
        ? chatAsksOf({ items, task, readAt, given, isWorking })
        : undefined,
    [taskId, items, task, readAt, given, isWorking],
  );
}
