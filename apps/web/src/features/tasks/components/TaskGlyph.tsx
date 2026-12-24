"use client";

import { Spinner } from "@heroui/react";
import { Clock01Icon, HourglassIcon, PauseIcon, SparklesIcon } from "@icons";
import type { ReactNode } from "react";
import { TaskIconTile } from "@/features/tasks/components/TaskIconTile";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

const GLYPH = "size-4";

/** What a GAIA task is doing, or how it starts, for one that has no icon of its own. */
function glyphOf(task: Task): ReactNode {
  if (task.state === "paused") return <PauseIcon className={GLYPH} />;
  if (task.state === "running")
    return <Spinner size="sm" color={task.icon ? "current" : "accent"} />;
  if (task.state === "scheduled") return <Clock01Icon className={GLYPH} />;
  if (task.state === "waiting" && !task.when.watch)
    return <HourglassIcon className={GLYPH} />;
  if (task.when.kind === "anytime") return <SparklesIcon className={GLYPH} />;
  const Icon = WHEN_ICONS[task.when.kind];
  return <Icon className={GLYPH} />;
}

/** The state's mark, in the colour you gave the task or a quiet grey. */
export function StateMark({ task }: { task: Task }) {
  return (
    <span
      className={task.icon ? "flex text-picked" : "flex text-ink-muted"}
      style={task.icon && { "--picked": task.icon.color }}
    >
      {glyphOf(task)}
    </span>
  );
}

/** The square a GAIA task leads with in the list: the icon you gave it, or what it is doing. */
export function TaskGlyph({ task }: { task: Task }) {
  if (task.icon?.name) return <TaskIconTile icon={task.icon} size={28} />;
  return (
    <span
      className={cn(
        "flex size-7 shrink-0 translate-y-0.5 items-center justify-center rounded-lg",
        task.icon ? "bg-picked-soft" : "bg-tint",
      )}
      style={task.icon && { "--picked": task.icon.color }}
    >
      <StateMark task={task} />
    </span>
  );
}
