"use client";

import { TodoRow, type TodoRowProps } from "@shared/cards/TodoRow";
import { isTrackedTodo } from "@shared/todos";
import { memo, useCallback, useEffect, useRef } from "react";

/** How long the pointer must rest on a row before its workflow is worth fetching. */
const HOVER_INTENT_MS = 150;

interface TodoItemProps extends TodoRowProps {
  onPrefetchWorkflow?: (todoId: string) => void;
}

/** A to-do row that readies its workflow while the pointer rests on it. */
export const TodoItem = memo(function TodoItem({
  onPrefetchWorkflow,
  ...row
}: TodoItemProps) {
  const { todo } = row;
  // A fast mouse pass over the list used to fire one request per row.
  const hoverTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancel = useCallback(() => {
    if (hoverTimer.current) clearTimeout(hoverTimer.current);
  }, []);
  useEffect(() => cancel, [cancel]);

  const canPrefetch = onPrefetchWorkflow && !isTrackedTodo(todo);
  const prefetchSoon = () => {
    cancel();
    hoverTimer.current = setTimeout(
      () => onPrefetchWorkflow?.(todo.id),
      HOVER_INTENT_MS,
    );
  };

  return (
    <div
      className="w-full"
      onMouseEnter={canPrefetch ? prefetchSoon : undefined}
      onMouseLeave={canPrefetch ? cancel : undefined}
    >
      <TodoRow {...row} />
    </div>
  );
});
