"use client";

import { Spinner } from "@heroui/react";
import { Clock01Icon, HourglassIcon, PauseIcon, SparklesIcon } from "@icons";
import type { ReactNode } from "react";
import { TaskIconTile } from "@/features/tasks/components/TaskIconTile";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import { WHEN_COLORS } from "@/features/tasks/icons/taskIconStyle";
import type { Task } from "@/features/tasks/model/taskModel.types";

const GLYPH = "size-4";

/** What a GAIA task is doing, or how it starts, for one that has no icon of its own. */
function glyphOf(task: Task): ReactNode {
  if (task.state === "paused") return <PauseIcon className={GLYPH} />;
  if (task.state === "running") return <Spinner size="sm" color="current" />;
  if (task.state === "scheduled") return <Clock01Icon className={GLYPH} />;
  if (task.state === "waiting" && !task.when.watch)
    return <HourglassIcon className={GLYPH} />;
  if (task.when.kind === "anytime") return <SparklesIcon className={GLYPH} />;
  const Icon = WHEN_ICONS[task.when.kind];
  return <Icon className={GLYPH} />;
}

/** The colour you gave the task, or the one of what starts it. */
export const colorOf = (task: Task) =>
  task.icon?.color ?? WHEN_COLORS[task.when.kind];

/** The state's mark, in the task's colour. */
export function StateMark({ task }: { task: Task }) {
  return (
    <span className="flex text-picked" style={{ "--picked": colorOf(task) }}>
      {glyphOf(task)}
    </span>
  );
}

/** The square a GAIA task leads with in the list: the icon you gave it, or what it is doing. */
export function TaskGlyph({ task }: { task: Task }) {
  if (task.icon?.name) return <TaskIconTile icon={task.icon} size={28} />;
  return (
    <span
      className="flex size-7 shrink-0 translate-y-0.5 items-center justify-center rounded-lg bg-picked-soft"
      style={{ "--picked": colorOf(task) }}
    >
      <StateMark task={task} />
    </span>
  );
}
