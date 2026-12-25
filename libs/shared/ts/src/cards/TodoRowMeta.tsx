import {
  Box,
  Chip,
  shapeVariants,
  Text,
  toneVariants,
  usePickedInk,
} from "@card-kit";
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
import { formatDistanceToNow } from "date-fns";
import type { ComponentProps, ComponentType, ReactNode } from "react";
import { isTrackedTodo } from "../todos/tracked";
import type { Project, Todo } from "../types/todo";
import { Priority } from "../types/todo";
import { FIXED_LOCALE, formatDay } from "../utils/dateUtils";

const PRIORITY_CHIP_CLASS: Record<Priority, string> = {
  [Priority.HIGH]: "text-danger bg-danger-soft",
  [Priority.MEDIUM]: "text-warning bg-warning-soft",
  [Priority.LOW]: "text-tag-blue bg-tag-blue-soft",
  [Priority.NONE]: "text-ink-faint",
};

const MUTED = toneVariants({ tone: "muted" });

const capitalize = (value: string) =>
  value.charAt(0).toUpperCase() + value.slice(1);

interface MetaChipProps {
  icon: ComponentType<{
    width?: number;
    height?: number;
    className?: string;
    color?: string;
    style?: object;
  }>;
  color?: ComponentProps<typeof Chip>["color"];
  className?: string;
  /** A colour of its own for the icon and label. */
  tint?: string | null;
  children: ReactNode;
}

function MetaChip({
  icon: Icon,
  color,
  className,
  tint,
  children,
}: Readonly<MetaChipProps>) {
  const pickedInk = usePickedInk();
  return (
    <Chip
      size="sm"
      variant="soft"
      color={color}
      className={shapeVariants({ shape: "sm", className })}
    >
      <Icon
        width={15}
        height={15}
        className="mx-1"
        color={tint ?? undefined}
        style={tint ? { color: tint } : undefined}
      />
      <Chip.Label>
        <Text style={tint ? { color: pickedInk(tint) } : undefined}>
          {children}
        </Text>
      </Chip.Label>
    </Chip>
  );
}

const dueColor = (isToday: boolean, isOverdue: boolean) => {
  if (isToday) return "success";
  return isOverdue ? "danger" : "default";
};

interface TodoRowMetaProps {
  todo: Todo;
  project?: Pick<Project, "name" | "color">;
  scheduledLabel?: string;
  isToday: boolean;
  isOverdue: boolean;
}

/** Chips for a todo's due date, schedule, project, labels, priority and checklist. */
export function TodoRowMeta({
  todo,
  project,
  scheduledLabel,
  isToday,
  isOverdue,
}: Readonly<TodoRowMetaProps>) {
  const isTracked = isTrackedTodo(todo);
  const priority = todo.priority as Priority;
  const hasPriority = priority && priority !== Priority.NONE;
  const hasMeta =
    hasPriority ||
    todo.due_date ||
    scheduledLabel ||
    todo.expires_at ||
    isTracked ||
    todo.sub_todo_count > 0 ||
    todo.labels.length > 0;
  if (!hasMeta) return null;

  const done = todo.subtasks.filter((subtask) => subtask.completed).length;

  return (
    <Box className="mt-2 flex flex-wrap items-center gap-1">
      {todo.due_date && (
        <MetaChip
          icon={CalendarCheckOut01Icon}
          color={dueColor(isToday, isOverdue)}
        >
          {formatDay(todo.due_date, "fullDay", FIXED_LOCALE)}
        </MetaChip>
      )}
      {scheduledLabel && (
        <MetaChip icon={Clock01Icon} color="accent">
          {scheduledLabel}
        </MetaChip>
      )}
      {/* Read at render: a cached label would freeze while the page stays open. */}
      {todo.expires_at && (
        <MetaChip icon={AlertCircleIcon} color="warning">
          {`Expires ${formatDistanceToNow(new Date(todo.expires_at), { addSuffix: true })}`}
        </MetaChip>
      )}
      {isTracked && (
        <MetaChip icon={AiBrainIcon} color="accent">
          Tracked
        </MetaChip>
      )}
      {todo.sub_todo_count > 0 && (
        <MetaChip icon={TaskDone01Icon} className={MUTED}>
          {todo.sub_todo_count} sub-todos
        </MetaChip>
      )}
      {project && (
        <MetaChip icon={Folder02Icon} tint={project.color}>
          {project.name}
        </MetaChip>
      )}
      {todo.labels.map((label) => (
        <MetaChip key={label} icon={Tag01Icon} className={MUTED}>
          {capitalize(label)}
        </MetaChip>
      ))}
      {hasPriority && (
        <MetaChip icon={Flag02Icon} className={PRIORITY_CHIP_CLASS[priority]}>
          {capitalize(priority)}
        </MetaChip>
      )}
      {todo.subtasks.length > 0 && (
        <MetaChip icon={CheckmarkCircle02Icon} className={MUTED}>
          {`${done}/${todo.subtasks.length} checklist`}
        </MetaChip>
      )}
    </Box>
  );
}
