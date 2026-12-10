"use client";

import { Comment01Icon } from "@icons";
import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";
import { AppIcon } from "./AppIcon";
import { isRepeating, type Task, type TaskRun } from "./taskModel";

/** The latest runs shown before the record offers the rest. */
const RECENT_RUNS = 3;

/** A run's outcome in one word; colour is kept for the one that needs attention. */
const RUN_OUTCOME: Record<TaskRun["outcome"], string> = {
  success: "Done",
  failed: "Failed",
  skipped: "Skipped",
  running: "Running",
  history: "Logged",
};

const EMPTY = "text-sm leading-6 text-zinc-500";

/** "Today, 8:00 AM" as the day it ran and the time it ran. */
function splitWhen(at: string): { day: string; time: string } {
  if (at === "Just now") return { day: "Today", time: at };
  const comma = at.lastIndexOf(", ");
  if (comma === -1) return { day: at, time: "" };
  return { day: at.slice(0, comma), time: at.slice(comma + 2) };
}

interface RunDay {
  day: string;
  runs: TaskRun[];
}

/** The runs as days, newest first, so a long record stays scannable. */
function byDay(runs: TaskRun[]): RunDay[] {
  const days: RunDay[] = [];
  for (const run of runs) {
    const { day } = splitWhen(run.at);
    const last = days.at(-1);
    if (last?.day === day) last.runs.push(run);
    else days.push({ day, runs: [run] });
  }
  return days;
}

function Notes({ task }: { task: Task }) {
  if (!task.canvas?.length) {
    return <p className={EMPTY}>GAIA keeps its notes here once it starts.</p>;
  }
  return (
    <div className="space-y-3">
      {task.canvas.map((section) => (
        <section key={section.heading}>
          <h4 className="text-[13px] font-medium text-zinc-400">
            {section.heading}
          </h4>
          <p className="mt-0.5 text-sm leading-6 text-zinc-300">
            {section.body}
          </p>
        </section>
      ))}
    </div>
  );
}

/** One run: when it ran, what happened, how it ended; open, what GAIA did. */
function RunLine({
  run,
  isOpen,
  onToggle,
}: {
  run: TaskRun;
  isOpen: boolean;
  onToggle: () => void;
}) {
  const [showLog, setShowLog] = useState(false);
  const { time } = splitWhen(run.at);
  const isLongLog =
    (run.log?.split("\n").length ?? 0) > 4 || (run.log?.length ?? 0) > 240;
  return (
    <li>
      <div className="relative -mx-2">
        <GaiaButton
          aria-label={`${run.summary}, ${run.at}`}
          aria-expanded={isOpen}
          variant="row"
          shape="sm"
          inset="none"
          onPress={onToggle}
          className="absolute inset-0 h-full w-full min-w-0"
        />
        <div className="pointer-events-none relative flex min-h-9 items-center gap-3 px-2 py-1.5">
          <span className="w-16 shrink-0 text-xs tabular-nums text-zinc-500">
            {time}
          </span>
          <p
            title={run.summary}
            className="min-w-0 flex-1 truncate text-sm leading-5 text-zinc-200"
          >
            {run.summary}
          </p>
          <span
            className={cn(
              "shrink-0 text-xs leading-5",
              run.outcome === "failed" ? "text-red-400" : "text-zinc-500",
            )}
          >
            {RUN_OUTCOME[run.outcome]}
          </span>
        </div>
      </div>
      {isOpen && (
        <div className="space-y-2 pr-2 pb-2">
          <p className="text-[13px] leading-5 text-zinc-300">{run.summary}</p>
          {run.error && (
            <p className="text-[13px] leading-5 text-red-400">{run.error}</p>
          )}
          {run.log && (
            <div className="space-y-1">
              <p
                className={cn(
                  "whitespace-pre-line break-words text-[13px] leading-5 text-zinc-400",
                  !showLog && "line-clamp-4",
                )}
              >
                {run.log}
              </p>
              {isLongLog && (
                <GaiaButton
                  size="sm"
                  variant="text"
                  inset="tight"
                  tone="faint"
                  hoverTone="bright"
                  aria-expanded={showLog}
                  onPress={() => setShowLog((shown) => !shown)}
                  className="h-7 min-w-0 text-[13px]"
                >
                  {showLog ? "Show less" : "Show full log"}
                </GaiaButton>
              )}
            </div>
          )}
          {run.trace.length > 0 && (
            <ol className="space-y-1">
              {run.trace.map((call) => (
                <li
                  key={`${call.app}-${call.text}`}
                  className="flex items-start gap-2 text-[13px] leading-5 text-zinc-400"
                >
                  <span className="flex h-5 shrink-0 items-center">
                    <AppIcon id={call.app} size={14} />
                  </span>
                  {call.text}
                </li>
              ))}
            </ol>
          )}
        </div>
      )}
    </li>
  );
}

function Runs({ runs }: { runs: TaskRun[] }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  // A history row is imported activity, not a run; the record shows only runs.
  const listed = runs.filter((run) => run.outcome !== "history");
  if (listed.length === 0) return <p className={EMPTY}>It hasn't run yet.</p>;
  const visible = showAll ? listed : listed.slice(0, RECENT_RUNS);
  return (
    <div className="space-y-0.5">
      {byDay(visible).map((group) => (
        <section key={group.day}>
          <h4 className="pt-2 pb-1 text-xs font-medium text-zinc-500 first:pt-0">
            {group.day}
          </h4>
          <ul className="space-y-0.5">
            {group.runs.map((run) => (
              <RunLine
                key={run.id}
                run={run}
                isOpen={openId === run.id}
                onToggle={() => setOpenId(openId === run.id ? null : run.id)}
              />
            ))}
          </ul>
        </section>
      ))}
      {listed.length > RECENT_RUNS && (
        <div className="pt-1">
          <GaiaButton
            size="sm"
            variant="text"
            inset="tight"
            tone="faint"
            hoverTone="bright"
            aria-expanded={showAll}
            onPress={() => setShowAll((all) => !all)}
            className="h-7 min-w-0 text-[13px]"
          >
            {showAll ? "Show fewer" : `Show all ${listed.length} runs`}
          </GaiaButton>
        </div>
      )}
    </div>
  );
}

type SectionKey = "runs" | "notes";

/**
 * GAIA's side of a task: its runs (task_runs) and its notes (canvas), as two
 * plain text toggles with the chat one quiet action beside them.
 */
export default function TaskRecord({ task }: { task: Task }) {
  const runs = {
    key: "runs" as const,
    title: "Runs",
    body: <Runs runs={task.runs} />,
  };
  const notes = {
    key: "notes" as const,
    title: "Notes",
    body: <Notes task={task} />,
  };
  const sections: {
    key: SectionKey;
    title: string;
    body: ReactNode;
  }[] =
    // Each time a watch tells you is a run, so a watch leads with them as a repeat does.
    isRepeating(task.when) || task.when.watch ? [runs, notes] : [notes, runs];
  const [active, setActive] = useState<SectionKey>(sections[0].key);
  const current =
    sections.find((section) => section.key === active) ?? sections[0];
  return (
    <section className="space-y-1">
      <div className="-mx-2 flex h-7 items-center gap-1">
        {sections.map((section) => (
          <GaiaButton
            key={section.key}
            size="sm"
            variant="text"
            inset="tight"
            tone={active === section.key ? "strong" : "faint"}
            hoverTone="bright"
            aria-pressed={active === section.key}
            onPress={() => setActive(section.key)}
            className="h-7 min-w-0 text-[13px]"
          >
            {section.title}
          </GaiaButton>
        ))}
        <GaiaButton
          size="sm"
          variant="text"
          inset="tight"
          tone="faint"
          hoverTone="bright"
          className="ml-auto h-7 min-w-0 gap-1.5 text-[13px]"
        >
          <Comment01Icon className="size-3.5" />
          Open chat
        </GaiaButton>
      </div>
      {current.body}
    </section>
  );
}
