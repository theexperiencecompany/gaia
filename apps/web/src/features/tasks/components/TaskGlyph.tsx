"use client";

import { Spinner } from "@heroui/react";
import { Clock01Icon, HourglassIcon, PauseIcon, SparklesIcon } from "@icons";
import type { ReactNode } from "react";
import { TaskIconTile } from "@/features/tasks/components/TaskIconTile";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import { TASK_ICON_BG_ALPHA } from "@/features/tasks/icons/taskIconStyle";
import { offLabel } from "@/features/tasks/model/statusModel";
import type { Task, WhenKind } from "@/features/tasks/model/taskModel.types";

const STARTS: Record<WhenKind, string> = {
  anytime: "Runs when you ask",
  at: "Scheduled",
  schedule: "Repeats",
  event: "Runs when something happens",
  watch: "Watching",
  follow: "Runs after another task",
};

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

/** The same in words, for the panel's tile to say on hover. */
export function glyphLabel(task: Task): string {
  if (task.state === "paused") return offLabel(task);
  if (task.state === "running") return "Working on it";
  if (task.state === "scheduled") return "Scheduled";
  if (task.state === "waiting" && !task.when.watch) return "Waiting";
  return STARTS[task.when.kind];
}

/** The state's mark, in the colour you gave the task or a quiet grey. */
export function StateMark({ task }: { task: Task }) {
  return (
    <span
      className="flex text-zinc-400"
      style={task.icon && { color: task.icon.color }}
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
      className="flex size-7 shrink-0 translate-y-0.5 items-center justify-center rounded-lg bg-white/[0.05]"
      style={
        task.icon && {
          backgroundColor: `${task.icon.color}${TASK_ICON_BG_ALPHA}`,
        }
      }
    >
      <StateMark task={task} />
    </span>
  );
}
