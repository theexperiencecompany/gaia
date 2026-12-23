"use client";

import { useParams } from "next/navigation";
import { ChevronLeft } from "@/components/shared/icons";
import { LinkButton } from "@/components/shared/LinkButton";
import { useConversationRow } from "@/features/chat/hooks/useConversationList";

/**
 * In a tracked todo's chat, the way back to the todo. The chat is in no list,
 * so without this the only way out of it is the browser's back button.
 */
export function TodoChatBackLink() {
  const { id } = useParams<{ id?: string }>();
  const todoId = useConversationRow(id)?.todo_id;

  if (!todoId) return null;

  return (
    <LinkButton href={`/todos?todoId=${todoId}`} size="sm" variant="ghost">
      <ChevronLeft className="size-4" />
      Back to task
    </LinkButton>
  );
}
