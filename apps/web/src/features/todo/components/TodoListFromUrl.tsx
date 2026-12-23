"use client";

import { useSearchParams } from "next/navigation";
import { useMemo } from "react";

import TodoListPage from "@/features/todo/components/TodoListPage";
import { Priority, type TodoFilters } from "@/types/features/todoTypes";

function isPriority(value: string | null): value is Priority {
  return (Object.values(Priority) as (string | null)[]).includes(value);
}

/** The task list for the project, priority and completed filters in the URL. */
export function TodoListFromUrl() {
  const searchParams = useSearchParams();
  const project = searchParams.get("project");
  const priority = searchParams.get("priority");
  const completed = searchParams.get("completed") === "true";

  const filters = useMemo<TodoFilters>(
    () => ({
      ...(project ? { project_id: project } : {}),
      ...(isPriority(priority) ? { priority } : {}),
      completed,
    }),
    [project, priority, completed],
  );

  return <TodoListPage filters={filters} />;
}
