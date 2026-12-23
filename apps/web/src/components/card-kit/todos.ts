import type { TodoUpdate } from "@shared/types";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { todoApi } from "@/features/todo/api/todoApi";
import { useTodoStore } from "@/stores/todoStore";

export { TodoLinkPreview as LinkPreview } from "@/features/todo/components/TodoLinkPreview";

/** Saves a todo a card shows, which the todos page may never have loaded. */
export async function updateTodo(id: string, updates: TodoUpdate) {
  const saved = await todoApi.updateTodo(id, updates);
  const { updateTodoOptimistic, refreshCounts } = useTodoStore.getState();
  updateTodoOptimistic(id, saved);
  void refreshCounts();
}

export const useUserTimezone = () => useCurrentUser()?.timezone ?? undefined;
