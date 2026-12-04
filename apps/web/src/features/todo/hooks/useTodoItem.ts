"use client";

import { FIXED_LOCALE, formatDate } from "@shared/utils";
import { useMemo } from "react";
import { getBrowserTimezone } from "@/lib/timezone";
import type { Project, Todo, TodoUpdate } from "@/types/features/todoTypes";

const formatScheduledLabel = (
  scheduledAt: string | null | undefined,
  timezone: string | undefined,
): string | undefined => {
  if (!scheduledAt) return undefined;
  const resolvedTimezone =
    timezone && timezone.trim() !== "" ? timezone : getBrowserTimezone();
  return formatDate(scheduledAt, "dayTime", {
    locale: FIXED_LOCALE,
    timeZone: resolvedTimezone,
  });
};

interface UseTodoItemParams {
  todo: Todo;
  projects: Project[];
  onUpdate: (todoId: string, updates: TodoUpdate) => void;
  /** User's preferred timezone; falls back to the browser timezone. Passed
   *  down from the list so every row doesn't subscribe to the user query. */
  timezone?: string;
}

export function useTodoItem({
  todo,
  projects,
  onUpdate,
  timezone,
}: UseTodoItemParams) {
  const handleToggleComplete = (e: React.ChangeEvent<HTMLInputElement>) => {
    e.stopPropagation();
    const newCompletedState = !todo.completed;

    onUpdate(todo.id, { completed: newCompletedState });
  };

  // Format scheduled time in the user's preferred timezone so it matches the
  // task-edit modal / ScheduledFieldChip instead of the browser's local timezone.
  const scheduledLabel = useMemo(
    () => formatScheduledLabel(todo.scheduled_at, timezone),
    [todo.scheduled_at, timezone],
  );

  const todoProject = projects?.find((p) => p.id === todo.project_id);

  const isOverdue = useMemo(
    () =>
      !!todo.due_date &&
      new Date(todo.due_date) < new Date() &&
      !todo.completed,
    [todo.due_date, todo.completed],
  );

  const isToday = useMemo(() => {
    if (!todo.due_date || todo.completed) return false;
    const d = new Date(todo.due_date);
    const now = new Date();
    return (
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate()
    );
  }, [todo.due_date, todo.completed]);

  const titleClassName = `text-base font-normal ${
    todo.completed ? "text-zinc-500 line-through" : ""
  }`;

  return {
    handleToggleComplete,
    scheduledLabel,
    todoProject,
    isOverdue,
    isToday,
    titleClassName,
  };
}
