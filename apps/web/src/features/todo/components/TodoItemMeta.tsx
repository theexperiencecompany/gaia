"use client";

import { Chip } from "@heroui/react";
import {
  AiBrainIcon,
  AlertCircleIcon,
  CalendarCheckOut01Icon,
  CheckmarkCircle02Icon,
  Clock01Icon,
  Flag02Icon,
  Folder02Icon,
  Tag01Icon,
  TaskDone01Icon,
} from "@icons";
import { isTrackedTodo } from "@shared/todos";
import { FIXED_LOCALE, formatDay } from "@shared/utils";
import { formatDistanceToNow } from "date-fns";
import { memo } from "react";
import { shapeVariants } from "@/components/shared/shape";
import { toneVariants } from "@/components/shared/tone";
import { Priority, type Project, type Todo } from "@/types/features/todoTypes";
import { inkFromColor } from "@/utils/colorUtils";

interface TodoItemMetaProps {
  todo: Todo;
  todoProject: Project | undefined;
  scheduledLabel: string | undefined;
  isToday: boolean;
  isOverdue: boolean;
}

const PRIORITY_CHIP_CLASS: Record<Priority, string> = {
  [Priority.HIGH]: "text-red-400 bg-red-400/10",
  [Priority.MEDIUM]: "text-yellow-400 bg-yellow-400/10",
  [Priority.LOW]: "text-blue-400 bg-blue-400/10",
  [Priority.NONE]: "text-zinc-500",
};

const todoHasMeta = (todo: Todo): boolean =>
  todo.priority !== Priority.NONE ||
  !!todo.due_date ||
  !!todo.scheduled_at ||
  !!todo.expires_at ||
  isTrackedTodo(todo) ||
  todo.sub_todo_count > 0 ||
  todo.labels.length > 0;

const dueChipColor = (isToday: boolean, isOverdue: boolean) => {
  if (isToday) return "success";
  return isOverdue ? "danger" : "default";
};

const capitalize = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1);

function TodoPriorityChip({ priority }: { priority: Todo["priority"] }) {
  if (!priority || priority === Priority.NONE) return null;
  return (
    <div className="flex items-center gap-1">
      <Chip
        size="sm"
        variant="soft"
        className={shapeVariants({
          shape: "sm",
          className: `px-2 ${PRIORITY_CHIP_CLASS[priority]}`,
        })}
      >
        <Flag02Icon width={15} height={15} className="mx-1" />
        <Chip.Label>{capitalize(priority)}</Chip.Label>
      </Chip>
    </div>
  );
}

// Chips describing a todo's due date, schedule, project, labels and priority.
export const TodoItemMeta = memo(function TodoItemMeta({
  todo,
  todoProject,
  scheduledLabel,
  isToday,
  isOverdue,
}: TodoItemMetaProps) {
  // Computed at render, not memoized: formatDistanceToNow reads the current
  // time, so caching it on expires_at alone freezes the label while the page
  // stays open.
  const expiresLabel = todo.expires_at
    ? formatDistanceToNow(new Date(todo.expires_at), {
        addSuffix: true,
      })
    : null;

  if (!todoHasMeta(todo)) return null;

  return (
    <div className="mt-2 flex flex-wrap items-center gap-1">
      {todo.due_date && (
        <Chip
          className={shapeVariants({
            shape: "sm",
            className: "flex items-center",
          })}
          size="sm"
          color={dueChipColor(isToday, isOverdue)}
          variant="soft"
        >
          <CalendarCheckOut01Icon width={16} height={16} className="mx-1" />
          <Chip.Label>
            {formatDay(todo.due_date, "fullDay", FIXED_LOCALE)}
          </Chip.Label>
        </Chip>
      )}

      {todo.scheduled_at && (
        <Chip
          className={shapeVariants({
            shape: "sm",
            className: "flex items-center",
          })}
          size="sm"
          color="accent"
          variant="soft"
        >
          <Clock01Icon width={16} height={16} className="mx-1" />
          <Chip.Label>{scheduledLabel}</Chip.Label>
        </Chip>
      )}

      {todo.expires_at && (
        <Chip
          className={shapeVariants({
            shape: "sm",
            className: "flex items-center",
          })}
          size="sm"
          color="warning"
          variant="soft"
        >
          <AlertCircleIcon width={16} height={16} className="mx-1" />
          <Chip.Label>Expires {expiresLabel}</Chip.Label>
        </Chip>
      )}

      {isTrackedTodo(todo) && (
        <Chip
          className={shapeVariants({
            shape: "sm",
            className: "flex items-center",
          })}
          size="sm"
          color="accent"
          variant="soft"
        >
          <AiBrainIcon width={14} height={14} className="mx-1" />
          <Chip.Label>Tracked</Chip.Label>
        </Chip>
      )}

      {todo.sub_todo_count > 0 && (
        <Chip
          className={shapeVariants({
            shape: "sm",
            className: toneVariants({
              tone: "muted",
              className: "flex items-center",
            }),
          })}
          size="sm"
          variant="soft"
        >
          <TaskDone01Icon width={15} height={15} className="mx-1" />
          <Chip.Label>{todo.sub_todo_count} sub-todos</Chip.Label>
        </Chip>
      )}

      {todoProject && (
        <Chip
          className={shapeVariants({ shape: "sm" })}
          size="sm"
          variant="soft"
          style={
            todoProject.color
              ? { color: inkFromColor(todoProject.color) }
              : undefined
          }
        >
          <Folder02Icon width={15} height={15} className="mx-1" />
          <Chip.Label>{todoProject.name}</Chip.Label>
        </Chip>
      )}

      <div className="flex items-center gap-1">
        {todo.labels.map((label) => (
          <Chip
            key={label}
            size="sm"
            variant="soft"
            className={shapeVariants({
              shape: "sm",
              className: toneVariants({
                tone: "muted",
                className: "flex items-center",
              }),
            })}
          >
            <Tag01Icon width={17} height={17} className="mx-1" />
            <Chip.Label>{capitalize(label)}</Chip.Label>
          </Chip>
        ))}
      </div>

      <TodoPriorityChip priority={todo.priority} />

      {/* Checklist progress */}
      {todo.subtasks.length > 0 && (
        <Chip
          size="sm"
          variant="soft"
          className={shapeVariants({
            shape: "sm",
            className: toneVariants({ tone: "muted" }),
          })}
        >
          <CheckmarkCircle02Icon width={15} height={15} className="mx-1" />
          <Chip.Label>
            {todo.subtasks.filter((s) => s.completed).length}/
            {todo.subtasks.length} checklist
          </Chip.Label>
        </Chip>
      )}
    </div>
  );
});
