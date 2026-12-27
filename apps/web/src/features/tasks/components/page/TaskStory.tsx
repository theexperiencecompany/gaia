"use client";

import { Spinner } from "@heroui/react";
import { Comment01Icon, SparklesIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { type ReactNode, useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { MarkTile } from "@/features/tasks/components/asks/MarkTile";
import { StoryHeader } from "@/features/tasks/components/asks/StoryHeader";
import { StoryLine } from "@/features/tasks/components/asks/StoryLine";
import { LiveRun } from "@/features/tasks/components/page/LiveRun";
import { RunStep } from "@/features/tasks/components/page/RunStep";
import TaskNote from "@/features/tasks/components/TaskNote";
import { useTaskRuns } from "@/features/tasks/hooks/useTasks";
import { runOf, whatIsNext } from "@/features/tasks/model/failureModel";
import { standingOf } from "@/features/tasks/model/statusModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** The latest runs shown before the rest is asked for. */
const RECENT_RUNS = 3;

const beganBy = (task: Task) => {
  if (task.isByGaia) return { who: "GAIA", did: "set this up for you" };
  return { who: "You", did: task.isFromChat ? "asked GAIA" : "set this up" };
};

/** What GAIA's task is for, what came of it so far, and where it stands: its page's middle. */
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
  const over = runs.filter(({ outcome }) => outcome !== "running");
  // The newest comes first from the server; a story is read the other way round.
  const shown = (isAll ? over : over.slice(0, RECENT_RUNS)).toReversed();
  const isMore = isAll ? hasNextPage : over.length > RECENT_RUNS || hasNextPage;
  const { who, did } = beganBy(task);
  const { failure } = task;
  const now = standingOf(task);
  const isRunning = task.state === "running";
  const standing = (
    <p className="py-1">
      <span className="mr-1 font-medium text-ink">GAIA</span>{" "}
      <span className="text-ink-body">{now.text}</span>
      {now.detail && <span className="ml-2 text-ink-muted">{now.detail}</span>}
    </p>
  );
  return (
    <ol>
      <StoryLine
        mark={
          <MarkTile size={32}>
            {task.isByGaia ? <SparklesIcon /> : <Comment01Icon />}
          </MarkTile>
        }
      >
        <StoryHeader who={who} at={task.createdAt} isCompact={false}>
          <span className="text-ink-muted">{did}</span>
        </StoryHeader>
        {task.body !== undefined && (
          // An empty box would ask for words that are not needed.
          <div
            className={
              task.body
                ? surfaceVariants({ tone: "panel", className: "mt-2" })
                : "mt-1"
            }
          >
            <TaskNote
              label="What GAIA should do"
              placeholder="Add details for GAIA"
              value={task.body}
              onChange={(body) => update({ body })}
            />
          </div>
        )}
      </StoryLine>
      {isMore && (
        <StoryLine
          mark={<span className="size-2 rounded-full bg-control-hover" />}
        >
          <GaiaButton
            variant="text"
            inset="none"
            tone="muted"
            hoverTone="ink"
            onPress={() => (isAll ? void fetchNextPage() : setIsAll(true))}
            className="h-8 min-w-0 justify-start"
          >
            Show earlier
          </GaiaButton>
        </StoryLine>
      )}
      {shown
        .filter(({ id }) => id !== failure?.run_id)
        .map((run) => (
          <RunStep key={run.id} run={run} />
        ))}
      {failure ? (
        <RunStep
          isLast
          run={runs.find(({ id }) => id === failure.run_id) ?? runOf(failure)}
        >
          <p className={surfaceVariants({ className: "mt-2 text-ink-body" })}>
            {whatIsNext(failure)}
          </p>
          <div className="mt-3 space-y-3 empty:hidden">{children}</div>
        </RunStep>
      ) : (
        <StoryLine
          isLast
          mark={
            isRunning ? <Spinner size="sm" /> : <AppMark id="gaia" size={32} />
          }
        >
          {isRunning ? (
            <LiveRun chatId={task.chatId}>{standing}</LiveRun>
          ) : (
            standing
          )}
          <div className="mt-2 space-y-3 empty:hidden">{children}</div>
        </StoryLine>
      )}
    </ol>
  );
}
