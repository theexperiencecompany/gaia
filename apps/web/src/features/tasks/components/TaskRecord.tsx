"use client";

import { Spinner } from "@heroui/react";
import { AlertCircleIcon, NextIcon, Tick02Icon } from "@icons";
import type { TaskNote } from "@shared/api/generated";
import { type ReactNode, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import MarkdownRenderer from "@/features/chat/components/interface/MarkdownRenderer";
import { AppIcon } from "@/features/tasks/components/AppIcon";
import { Section } from "@/features/tasks/components/Section";
import { useTaskRuns } from "@/features/tasks/hooks/useTasks";
import { filledSections } from "@/features/tasks/model/filledSections";
import { plainText } from "@/features/tasks/model/plainText";
import type { Task, TaskRun } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

/** The latest runs shown before the record offers the rest. */
const RECENT_RUNS = 3;

/** A run's outcome as an icon, named on hover; colour is kept for the one that needs attention. */
const RUN_OUTCOME: Record<
  TaskRun["outcome"],
  { label: string; icon: ReactNode }
> = {
  success: {
    label: "Done",
    icon: <Tick02Icon className="size-4 text-zinc-500" />,
  },
  failed: {
    label: "Failed",
    icon: <AlertCircleIcon className="size-4 text-red-400" />,
  },
  skipped: {
    label: "Skipped",
    icon: <NextIcon className="size-3.5 text-zinc-600" />,
  },
  running: { label: "Running", icon: <Spinner size="sm" /> },
};

/** When a run happened, in the fewest words: today's time, otherwise its day. */
function shortWhen(at: string): string {
  const comma = at.lastIndexOf(", ");
  if (comma === -1) return at;
  const day = at.slice(0, comma);
  return day === "Today" ? at.slice(comma + 2) : day;
}

/** GAIA's files a person reads; its activity log repeats the runs above. */
const NOTE_TITLES: Partial<Record<TaskNote["kind"], string>> = {
  canvas: "Notes",
  observations: "What GAIA noticed",
};

const readableNotes = (task: Task) =>
  task.notes
    .filter((note) => NOTE_TITLES[note.kind])
    .map((note) => ({ ...note, body: filledSections(note.body) }))
    .filter((note) => note.body);

function Notes({ notes }: { notes: TaskNote[] }) {
  return (
    <div className="space-y-3">
      {notes.map((note) => (
        <section key={note.kind}>
          {notes.length > 1 && (
            <h4 className="text-[13px] font-medium text-zinc-400">
              {NOTE_TITLES[note.kind]}
            </h4>
          )}
          <MarkdownRenderer content={note.body} className="text-sm leading-6" />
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
  const outcome = RUN_OUTCOME[run.outcome];
  const words = plainText(run.summary);
  return (
    <li>
      <div
        title={[outcome.label, words, run.at].join("\n")}
        className="relative -mx-2"
      >
        <GaiaButton
          aria-label={`${words}, ${run.at}`}
          aria-expanded={isOpen}
          variant="row"
          shape="sm"
          inset="none"
          onPress={onToggle}
          className="absolute inset-0 h-full w-full min-w-0"
        />
        <div className="pointer-events-none relative flex min-h-8 items-start gap-3 px-2 py-1.5">
          <span
            role="img"
            aria-label={outcome.label}
            className="flex size-5 shrink-0 items-center justify-center"
          >
            {outcome.icon}
          </span>
          <p
            dir="auto"
            className={cn(
              "min-w-0 flex-1 text-sm leading-5 text-zinc-200",
              !isOpen && "truncate",
            )}
          >
            {isOpen ? run.at : words}
          </p>
          {!isOpen && (
            <span className="shrink-0 text-[13px] leading-5 tabular-nums text-zinc-500">
              {shortWhen(run.at)}
            </span>
          )}
        </div>
      </div>
      {isOpen && (
        <div className="space-y-2 pr-2 pb-2 pl-8">
          <MarkdownRenderer
            content={run.summary}
            className="text-sm leading-6"
          />
          {run.error && (
            <p className="text-[13px] leading-5 text-red-400">{run.error}</p>
          )}
          {run.trace.length > 0 && (
            <ol className="space-y-1">
              {run.trace.map((call) => (
                <li
                  key={call.id}
                  className={cn(
                    "flex items-start gap-2 text-[13px] leading-5",
                    call.hasFailed ? "text-red-400" : "text-zinc-400",
                  )}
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

/** The latest few runs; the rest are fetched as they are asked for. */
function Runs({ taskId, count }: { taskId: string; count: number }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const { runs, isPending, hasNextPage, isFetchingNextPage, fetchNextPage } =
    useTaskRuns(taskId, true);
  if (isPending) return <Spinner size="sm" />;
  const visible = showAll ? runs : runs.slice(0, RECENT_RUNS);
  const more = (label: string, onPress: () => void) => (
    <GaiaButton
      size="sm"
      variant="text"
      inset="none"
      tone="faint"
      hoverTone="bright"
      isDisabled={isFetchingNextPage}
      onPress={onPress}
      className="h-7 min-w-0 text-[13px]"
    >
      {label}
    </GaiaButton>
  );
  return (
    <div>
      <ul>
        {visible.map((run) => (
          <RunLine
            key={run.id}
            run={run}
            isOpen={openId === run.id}
            onToggle={() => setOpenId(openId === run.id ? null : run.id)}
          />
        ))}
      </ul>
      {runs.length > RECENT_RUNS && (
        <div className="flex gap-4 pt-1">
          {showAll &&
            hasNextPage &&
            more("Show older", () => void fetchNextPage())}
          {more(showAll ? "Show fewer" : `Show all ${count}`, () =>
            setShowAll(!showAll),
          )}
        </div>
      )}
    </div>
  );
}

/** GAIA's side of a task: its runs and its notes, each folded to a line, and neither shown until there is one. */
export default function TaskRecord({
  task,
  update,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
}) {
  const notes = readableNotes(task);
  const { latestRun } = task;
  if (!latestRun && notes.length === 0) return null;
  return (
    <div className="space-y-1">
      {latestRun && (
        <Section
          title="Runs"
          onOpen={() =>
            latestRun.isUnseenFailure &&
            update({ latestRun: { ...latestRun, isUnseenFailure: false } })
          }
          after={
            <>
              {/* A failure you haven't looked at; opening the runs clears it. */}
              {latestRun.isUnseenFailure && RUN_OUTCOME.failed.icon}
              <span className="font-normal tabular-nums text-zinc-500">
                {task.runCount}
              </span>
            </>
          }
        >
          <Runs taskId={task.id} count={task.runCount} />
        </Section>
      )}
      {notes.length > 0 && (
        <Section title="Notes">
          <Notes notes={notes} />
        </Section>
      )}
    </div>
  );
}
