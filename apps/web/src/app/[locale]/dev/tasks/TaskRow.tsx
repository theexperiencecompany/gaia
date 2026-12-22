"use client";

import { CheckListIcon, Flag02Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import type { Priority } from "@/types/features/todoTypes";
import { IntegrationStack } from "./AppIcon";
import { titleWhenClipped } from "./clippedTitle";
import { type ChipTone, MetaChip } from "./MetaChip";
import TaskCheckbox from "./TaskCheckbox";
import { TaskGlyph } from "./TaskGlyph";
import { NEEDS } from "./taskIcons";
import {
  isRepeating,
  type Need,
  needOf,
  type Task,
  takesPriority,
} from "./taskModel";
import { WhenChip } from "./WhenChip";

interface TaskRowProps {
  task: Task;
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
  /** The task shown in the sidebar. */
  isSelected?: boolean;
  /** How many of the subtasks inside this task are done; they show when it is opened. */
  subtasks?: { done: number; total: number };
  /** Shown when a subtask surfaces outside its task, as in Needs you. */
  parentTitle?: string;
  /** In Needs you a row says only what it needs; priority and counts wait in the task. */
  isNeedFirst?: boolean;
}

const PRIORITY_TAG: Record<
  Exclude<Priority, "none">,
  { label: string; tone: ChipTone }
> = {
  high: { label: "High", tone: "danger" },
  medium: { label: "Medium", tone: "warning" },
  low: { label: "Low", tone: "info" },
};

function NeedChip({ need }: { need: Need }) {
  const { label, Icon } = NEEDS[need];
  return (
    <MetaChip tone="warning" icon={<Icon className="size-3.5" />}>
      {label}
    </MetaChip>
  );
}

/**
 * The one rule for the leading mark: every subtask gets a checkbox, and a
 * top-level task GAIA owns shows what it is doing.
 */
function Leading({ task, onToggleDone }: TaskRowProps) {
  if (task.assignee === "gaia" && !task.parentId)
    return <TaskGlyph task={task} />;
  const isDone = task.state === "done";
  return (
    <TaskCheckbox
      label={isDone ? `Reopen ${task.title}` : `Complete ${task.title}`}
      isSelected={isDone}
      onChange={() => onToggleDone(task)}
      priority={task.priority}
      isSubtask={Boolean(task.parentId)}
      className="pointer-events-auto"
    />
  );
}

function When({ task }: { task: Task }) {
  // A task that is switched off has no next run to show.
  if (task.state === "paused")
    return (
      <MetaChip>{isRepeating(task.when) ? "Disabled" : "Stopped"}</MetaChip>
    );
  return <WhenChip when={task.when} isReminder={task.isReminder} />;
}

export default function TaskRow(props: TaskRowProps) {
  const { task, subtasks, parentTitle, onOpen, isSelected, isNeedFirst } =
    props;
  const isDone = task.state === "done";
  const need = needOf(task);
  const priority =
    task.priority === "none" || !takesPriority(task.when)
      ? null
      : PRIORITY_TAG[task.priority];

  return (
    <li className="relative" onPointerEnter={titleWhenClipped}>
      <GaiaButton
        aria-label={`Open ${task.title}`}
        aria-current={isSelected || undefined}
        variant="row"
        shape="md"
        inset="none"
        onPress={() => onOpen(task)}
        className="absolute inset-0 h-full w-full min-w-0"
      />
      <div
        className={cn(
          "pointer-events-none relative flex gap-3.5 px-2 py-2",
          (isDone || (task.state === "paused" && !need)) && "opacity-45",
        )}
      >
        <span className="flex size-7 shrink-0 -translate-y-0.5 items-center justify-center">
          <Leading {...props} />
        </span>

        <div className="flex min-h-7 min-w-0 flex-1 items-center gap-2">
          <p
            dir="auto"
            data-full={task.title}
            className={cn(
              "truncate text-[15px] leading-6",
              isDone
                ? "text-zinc-400 line-through decoration-zinc-600"
                : "text-zinc-100",
              !task.title && "text-zinc-500",
            )}
          >
            {task.title || "Untitled"}
          </p>
          {parentTitle && (
            <span
              data-full={`in ${parentTitle}`}
              className="max-w-[40%] shrink-0 truncate text-[13px] text-zinc-500"
            >
              in {parentTitle}
            </span>
          )}
          {!isDone && !isNeedFirst && (
            <>
              {priority && (
                <MetaChip
                  tone={priority.tone}
                  icon={<Flag02Icon className="size-3.5" />}
                >
                  {priority.label}
                </MetaChip>
              )}
              {subtasks && (
                <MetaChip icon={<CheckListIcon className="size-3.5" />}>
                  {subtasks.done}/{subtasks.total}
                </MetaChip>
              )}
              {task.assignee === "gaia" && (
                <IntegrationStack ids={task.integrations} size={15} />
              )}
            </>
          )}
        </div>

        {!isDone && (
          <span className="flex h-7 shrink-0 items-center">
            {need ? <NeedChip need={need} /> : <When task={task} />}
          </span>
        )}
      </div>
    </li>
  );
}
