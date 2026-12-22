"use client";

import { Spinner, Tabs } from "@heroui/react";
import { AlertCircleIcon, NextIcon, Tick02Icon } from "@icons";
import { type ReactNode, useContext, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { cn } from "@/lib/utils";
import { AppIcon } from "./AppIcon";
import { PanelStyleContext } from "./panelStyle";
import { Section } from "./Section";
import { SectionTitle } from "./SectionTitle";
import type { Task, TaskRun } from "./taskModel";

/** The latest runs shown before the record offers the rest. */
const RECENT_RUNS = 3;

/** A run's outcome as an icon, named on hover; colour is kept for the one that needs attention. */
const RUN_OUTCOME: Record<
  Exclude<TaskRun["outcome"], "history">,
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

function Notes({ task }: { task: Task }) {
  return (
    <div className="space-y-3">
      {task.canvas?.map((section) => (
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
  const outcome =
    run.outcome === "history" ? undefined : RUN_OUTCOME[run.outcome];
  const isLongLog =
    (run.log?.split("\n").length ?? 0) > 4 || (run.log?.length ?? 0) > 240;
  return (
    <li>
      <div
        title={[outcome?.label, run.summary, run.at].filter(Boolean).join("\n")}
        className="relative -mx-2"
      >
        <GaiaButton
          aria-label={`${run.summary}, ${run.at}`}
          aria-expanded={isOpen}
          variant="row"
          shape="sm"
          inset="none"
          onPress={onToggle}
          className="absolute inset-0 h-full w-full min-w-0"
        />
        <div className="pointer-events-none relative flex h-8 items-center gap-3 px-2">
          <span
            role="img"
            aria-label={outcome?.label}
            className="flex size-5 shrink-0 items-center justify-center"
          >
            {outcome?.icon}
          </span>
          <p
            dir="auto"
            className="min-w-0 flex-1 truncate text-sm leading-5 text-zinc-200"
          >
            {run.summary}
          </p>
          <span className="shrink-0 text-[13px] tabular-nums text-zinc-500">
            {shortWhen(run.at)}
          </span>
        </div>
      </div>
      {isOpen && (
        <div className="space-y-2 pr-2 pb-2 pl-8">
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
  const visible = showAll ? runs : runs.slice(0, RECENT_RUNS);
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
        <div className="pt-1">
          <GaiaButton
            size="sm"
            variant="text"
            inset="none"
            tone="faint"
            hoverTone="bright"
            aria-expanded={showAll}
            onPress={() => setShowAll((all) => !all)}
            className="h-7 min-w-0 text-[13px]"
          >
            {showAll ? "Show fewer" : `Show all ${runs.length}`}
          </GaiaButton>
        </div>
      )}
    </div>
  );
}

const tabs = tabsVariants({ variant: "solid", panel: "flush" });

/**
 * GAIA's side of a task: its runs (task_runs) and its notes (canvas). Tabs only
 * when there are both; one alone gets a heading, and none leaves no trace.
 */
export default function TaskRecord({ task }: { task: Task }) {
  const { record } = useContext(PanelStyleContext);
  // A history row is imported activity, not a run; the record shows only runs.
  const runs = task.runs.filter((run) => run.outcome !== "history");
  const sections = [
    { id: "runs", title: "Runs", body: <Runs runs={runs} />, has: runs.length },
    {
      id: "notes",
      title: "Notes",
      body: <Notes task={task} />,
      has: task.canvas?.length,
    },
  ].filter((section) => section.has);
  if (sections.length === 0) return null;
  // Folded away, a run that failed still shows.
  const hasFailed = runs[0]?.outcome === "failed";
  if (record === "folded")
    return (
      <div className="space-y-1">
        {sections.map((section) => (
          <Section
            key={section.id}
            title={section.title}
            after={
              section.id === "runs" && (
                <>
                  {hasFailed && RUN_OUTCOME.failed.icon}
                  <span className="font-normal tabular-nums text-zinc-500">
                    {runs.length}
                  </span>
                </>
              )
            }
          >
            {section.body}
          </Section>
        ))}
      </div>
    );
  if (sections.length === 1)
    return (
      <section>
        <SectionTitle>{sections[0].title}</SectionTitle>
        {sections[0].body}
      </section>
    );
  return (
    <Tabs defaultSelectedKey="runs" className={tabs.base()}>
      <Tabs.List
        aria-label="Runs and notes"
        className={tabs.tabList({ className: "w-full" })}
      >
        {sections.map((section) => (
          <Tabs.Tab key={section.id} id={section.id} className={tabs.tab()}>
            {section.title}
            <Tabs.Indicator className={tabs.tabIndicator()} />
          </Tabs.Tab>
        ))}
      </Tabs.List>
      {sections.map((section) => (
        <Tabs.Panel
          key={section.id}
          id={section.id}
          className={tabs.tabPanel({ className: "mt-2" })}
        >
          {section.body}
        </Tabs.Panel>
      ))}
    </Tabs>
  );
}
