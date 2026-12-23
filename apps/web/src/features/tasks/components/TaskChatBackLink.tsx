"use client";

import { useParams } from "next/navigation";
import { ChevronLeft } from "@/components/shared/icons";

import { LinkButton } from "@/components/shared/LinkButton";
import { useConversationRow } from "@/features/chat/hooks/useConversationList";
import { TASKS_PATH } from "@/features/tasks/constants";

/**
 * In a task's chat, the way back to the task. The chat is in no list, so without
 * this the only way out of it is the browser's back button.
 */
export function TaskChatBackLink() {
  const { id } = useParams<{ id?: string }>();
  const taskId = useConversationRow(id)?.task_id;

  if (!taskId) return null;

  return (
    <LinkButton href={`${TASKS_PATH}/${taskId}`} size="sm" variant="ghost">
      <ChevronLeft className="size-4" />
      Back to task
    </LinkButton>
  );
}
