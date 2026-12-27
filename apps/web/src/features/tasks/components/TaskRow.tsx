"use client";

import { CheckListIcon, Flag02Icon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationStack } from "@/features/tasks/components/AppIcon";
import { titleWhenClipped } from "@/features/tasks/components/clippedTitle";
import { type ChipTone, MetaChip } from "@/features/tasks/components/MetaChip";
import TaskCheckbox from "@/features/tasks/components/TaskCheckbox";
import { TaskGlyph } from "@/features/tasks/components/TaskGlyph";
import { WhenChip } from "@/features/tasks/components/WhenChip";
import {
  doingLabel,
  needLabel,
  offLabel,
} from "@/features/tasks/model/statusModel";
import { isYours, takesPriority } from "@/features/tasks/model/taskModel";
import type { Priority, Task } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

interface TaskRowProps {
  task: Task;
  onToggleDone: (task: Task) => void;
  onOpen: (task: Task) => void;
}

const PRIORITY_TAG: Record<
  Exclude<Priority, "none">,
  { label: string; tone: ChipTone }
> = {
  high: { label: "High", tone: "danger" },
  medium: { label: "Medium", tone: "warning" },
  low: { label: "Low", tone: "info" },
};

/**
 * The one rule for the leading mark: every subtask and whatever is yours to do
 * gets a checkbox, and a top-level task GAIA works on shows what it is doing.
 */
function Leading({ task, onToggleDone }: TaskRowProps) {
  if (!isYours(task) && !task.parentId) return <TaskGlyph task={task} />;
  const isDone = task.state === "done";
  return (
    <TaskCheckbox
      label={isDone ? `Reopen ${task.title}` : `Complete ${task.title}`}
      isSelected={isDone}
      onChange={() => onToggleDone(task)}
      priority={task.priority}
      isSubtask={Boolean(task.parentId) && task.assignee === "you"}
      className="pointer-events-auto"
    />
  );
}

function When({ task }: { task: Task }) {
  // A task that is switched off has no next run to show.
  if (task.state === "paused") return <MetaChip>{offLabel(task)}</MetaChip>;
  const doing = doingLabel(task);
  if (doing)
    return (
      <span
        data-full={doing}
        className="max-w-72 truncate text-sm text-ink-muted"
      >
        {doing}
      </span>
    );
  return <WhenChip when={task.when} isReminder={task.isReminder} />;
}

export default function TaskRow(props: TaskRowProps) {
  const { task, onOpen, onToggleDone } = props;
  const isDone = task.state === "done";
  const need = needLabel(task);
  const priority =
    task.priority === "none" || !takesPriority(task.when)
      ? null
      : PRIORITY_TAG[task.priority];

  return (
    <li className="relative" onPointerEnter={titleWhenClipped}>
      <GaiaButton
        aria-label={`Open ${task.title}`}
        variant="row"
        inset="none"
        onPress={() => onOpen(task)}
        className="absolute inset-0 h-full w-full min-w-0"
      />
      <div
        className={cn(
          "pointer-events-none relative flex gap-3 px-2 py-2",
          (isDone || (task.state === "paused" && !need)) &&
            !task.isTidied &&
            "opacity-45",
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
              "truncate text-sm leading-5",
              isDone
                ? "text-ink-muted line-through decoration-line-strong"
                : "text-ink",
              !task.title && "text-ink-faint",
            )}
          >
            {task.title || "Untitled"}
          </p>
          {task.parentTitle && (
            <span
              data-full={`in ${task.parentTitle}`}
              className="max-w-[40%] shrink-0 truncate text-xs text-ink-faint"
            >
              in {task.parentTitle}
            </span>
          )}
          {!isDone && (
            <>
              {priority && (
                <MetaChip
                  tone={priority.tone}
                  icon={<Flag02Icon className="size-3.5" />}
                >
                  {priority.label}
                </MetaChip>
              )}
              {task.progress.total > 0 && (
                <MetaChip icon={<CheckListIcon className="size-3.5" />}>
                  {task.progress.done}/{task.progress.total}
                </MetaChip>
              )}
              {task.assignee === "gaia" && (
                <IntegrationStack
                  ids={task.apps.map((app) => app.id)}
                  size={15}
                />
              )}
            </>
          )}
        </div>

        {isDone && task.isTidied && (
          <span className="flex h-7 shrink-0 items-center gap-3 text-sm text-ink-muted">
            GAIA closed this
            <GaiaButton
              size="sm"
              variant="default-soft"
              onPress={() => onToggleDone(task)}
              className="pointer-events-auto h-7 text-sm"
            >
              Reopen
            </GaiaButton>
          </span>
        )}
        {!isDone && (
          <span className="flex h-7 shrink-0 items-center">
            {need ? (
              <MetaChip tone="warning">{need}</MetaChip>
            ) : (
              <When task={task} />
            )}
          </span>
        )}
      </div>
    </li>
  );
}
