"use client";

import { Spinner } from "@heroui/react";
import { Clock01Icon, HourglassIcon, PauseIcon, SparklesIcon } from "@icons";
import type { ReactNode } from "react";

import { TaskIconTile } from "./TaskIconTile";
import { WHEN_ICONS } from "./taskIcons";
import { isRepeating, type Task, type WhenKind } from "./taskModel";

const STARTS: Record<WhenKind, string> = {
  anytime: "Runs when you ask",
  at: "Scheduled",
  schedule: "Repeats",
  event: "Runs when something happens",
  watch: "Watching",
};

const GLYPH = "size-4 text-zinc-400";

/** What a GAIA task is doing, or how it starts, for one that has no icon of its own. */
export function glyphOf(task: Task): ReactNode {
  if (task.state === "paused") return <PauseIcon className={GLYPH} />;
  if (task.state === "running") return <Spinner size="sm" />;
  if (task.state === "scheduled" || task.waitingOn === "unplanned")
    return <Clock01Icon className={GLYPH} />;
  if (task.state === "waiting" && !task.when.watch)
    return <HourglassIcon className={GLYPH} />;
  if (task.when.kind === "anytime") return <SparklesIcon className={GLYPH} />;
  const Icon = WHEN_ICONS[task.when.kind];
  return <Icon className={GLYPH} />;
}

/** The same in words, for the panel's tile to say on hover. */
export function glyphLabel(task: Task): string {
  if (task.state === "paused")
    return isRepeating(task.when) ? "Disabled" : "Stopped";
  if (task.state === "running") return "Working on it";
  if (task.state === "scheduled") return "Scheduled";
  if (task.waitingOn === "unplanned") return "Not planned yet";
  if (task.state === "waiting" && !task.when.watch) return "Waiting";
  return STARTS[task.when.kind];
}

/** The square a GAIA task leads with in the list: the icon you gave it, or what it is doing. */
export function TaskGlyph({ task }: { task: Task }) {
  if (task.icon) return <TaskIconTile icon={task.icon} size={28} />;
  return (
    <span className="flex size-7 shrink-0 translate-y-0.5 items-center justify-center rounded-lg bg-white/[0.05]">
      {glyphOf(task)}
    </span>
  );
}
