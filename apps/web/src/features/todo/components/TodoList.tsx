"use client";

import { useVirtualizer } from "@tanstack/react-virtual";
import { useMemo } from "react";
import { TodoItem } from "@/features/todo/components/TodoItem";
import type { Project, Todo, TodoUpdate } from "@/types/features/todoTypes";

interface TodoListProps {
  todos: Todo[];
  projects: Project[];
  selectedTodoId?: string;
  onTodoUpdate: (todoId: string, updates: TodoUpdate) => void;
  onTodoClick?: (todo: Todo) => void;
  onRefresh?: () => void;
  onPrefetchWorkflow?: (todoId: string) => void;
  /** The element the list scrolls in; null until the parent has mounted it. */
  scrollElement: HTMLDivElement | null;
  timezone?: string;
}

export default function TodoList({
  todos,
  projects,
  selectedTodoId,
  onTodoUpdate,
  onTodoClick,
  onPrefetchWorkflow,
  scrollElement,
  timezone,
}: Readonly<TodoListProps>) {
  const sortedTodos = useMemo(() => {
    return [...todos].sort((a, b) => Number(a.completed) - Number(b.completed));
  }, [todos]);

  const virtualizer = useVirtualizer({
    count: sortedTodos.length,
    getScrollElement: () => scrollElement,
    estimateSize: () => 72,
    overscan: 5,
    paddingStart: 16,
    paddingEnd: 16,
  });

  if (sortedTodos.length === 0) {
    return (
      <div className="flex h-64 flex-col items-center justify-center text-zinc-400 sm:min-w-5xl">
        <p className="mb-2 text-lg">No tasks found</p>
        <p className="text-sm">Create a new task to get started</p>
      </div>
    );
  }

  return (
    <div className="flex w-full justify-center">
      <div
        style={{
          height: `${virtualizer.getTotalSize()}px`,
          position: "relative",
          width: "100%",
        }}
      >
        {virtualizer.getVirtualItems().map((virtualItem) => {
          const todo = sortedTodos[virtualItem.index];
          return (
            <div
              key={virtualItem.key}
              data-index={virtualItem.index}
              ref={virtualizer.measureElement}
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: "100%",
                transform: `translateY(${virtualItem.start}px)`,
              }}
              // className="border-b border-zinc-800"
            >
              <TodoItem
                todo={todo}
                isSelected={todo.id === selectedTodoId}
                projects={projects}
                onUpdate={onTodoUpdate}
                onClick={onTodoClick}
                onPrefetchWorkflow={onPrefetchWorkflow}
                timezone={timezone}
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}
