"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { Filled } from "@/features/tasks/components/asks/PlaceDots";
import { GaiaMark } from "@/features/tasks/components/GaiaMark";
import { LatestRun } from "@/features/tasks/components/page/LatestRun";
import { LiveRun } from "@/features/tasks/components/page/LiveRun";
import { Part } from "@/features/tasks/components/page/Part";
import { RunStep } from "@/features/tasks/components/page/RunStep";
import TaskNote from "@/features/tasks/components/TaskNote";
import { useTaskRuns } from "@/features/tasks/hooks/useTasks";
import { shortTime } from "@/features/tasks/model/askTime";
import { runOf, whatIsNext } from "@/features/tasks/model/failureModel";
import { standingOf } from "@/features/tasks/model/statusModel";
import type { Task, TaskRun } from "@/features/tasks/model/taskModel.types";

/** The runs before the last one shown until the rest is asked for. */
const EARLIER_RUNS = 3;

/** Where the task stands: what GAIA does right now, or what it waits for. */
function Standing({ task }: { task: Task }) {
  const { text, detail } = standingOf(task);
  const said = (
    <p className="py-1 leading-6">
      <span className="text-ink">{text}</span>
      {detail && <span className="ml-2 text-ink-muted">{detail}</span>}
    </p>
  );
  return (
    <div className="flex items-start gap-4">
      <GaiaMark size={32} />
      <div className="min-w-0 flex-1">
        {task.state === "running" ? (
          <LiveRun chatId={task.chatId} says={task.carryingOut && text}>
            {said}
          </LiveRun>
        ) : (
          said
        )}
        {task.carryingOut && <Filled {...task.carryingOut} />}
      </div>
    </div>
  );
}

/** The run that broke off, and what comes of that. */
function Failure({ task, runs }: { task: Task; runs: TaskRun[] }) {
  const { failure } = task;
  if (!failure) return null;
  return (
    <ol>
      <RunStep
        isLast
        run={runs.find(({ id }) => id === failure.run_id) ?? runOf(failure)}
      >
        <p className={surfaceVariants({ className: "mt-2 text-ink-body" })}>
          {whatIsNext(failure)}
        </p>
      </RunStep>
    </ol>
  );
}

/** GAIA's task on its page: where it stands, what came of it last, what came before, and what it was asked to do. */
export function TaskStory({
  task,
  update,
  children,
}: {
  task: Task;
  update: (patch: Partial<Task>) => void;
  /** What it has to show for now. */
  children?: ReactNode;
}) {
  const [isAll, setIsAll] = useState(false);
  const { runs, hasNextPage, fetchNextPage } = useTaskRuns(
    task.id,
    task.runCount > 0,
  );
  const [last, ...before] = runs.filter(
    ({ id, outcome }) => outcome !== "running" && id !== task.failure?.run_id,
  );
  const earlier = isAll ? before : before.slice(0, EARLIER_RUNS);
  const isMore = isAll
    ? hasNextPage
    : before.length > EARLIER_RUNS || hasNextPage;
  return (
    <div className="space-y-8">
      {task.failure ? (
        <Failure task={task} runs={runs} />
      ) : (
        <Standing task={task} />
      )}
      <div className="space-y-8 pl-12 empty:hidden">
        {children}
        {last && (
          <Part title="Last time" after={shortTime(last.startedAt)}>
            {last.outcome === "success" ? (
              <LatestRun run={last} />
            ) : (
              <ol>
                <RunStep run={last} isLast />
              </ol>
            )}
          </Part>
        )}
        {earlier.length > 0 && (
          <Part title="Before that">
            <ol>
              {earlier.map((run, at) => (
                <RunStep
                  key={run.id}
                  run={run}
                  isLast={at === earlier.length - 1}
                />
              ))}
            </ol>
            {isMore && (
              <GaiaButton
                size="sm"
                variant="default-soft"
                onPress={() => (isAll ? void fetchNextPage() : setIsAll(true))}
                className="text-sm"
              >
                Show earlier
              </GaiaButton>
            )}
          </Part>
        )}
        {task.body !== undefined && (
          <Part
            title={
              task.isByGaia ? "What GAIA set this up for" : "What you asked for"
            }
          >
            <div className={surfaceVariants({ tone: "panel" })}>
              <TaskNote
                label="What GAIA should do"
                placeholder="Add details for GAIA"
                value={task.body}
                onChange={(body) => update({ body })}
              />
            </div>
          </Part>
        )}
      </div>
    </div>
  );
}
