"use client";

import { AlertCircleIcon } from "@icons";
import type { TaskFailure } from "@shared/api/generated";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { useTryAgain } from "@/features/tasks/hooks/useTryAgain";
import { failedLine } from "@/features/tasks/model/failureModel";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** A task that did not work, in the list: when, why, and the way to set it going again. */
export function FailedRow({
  task,
  failure,
  onOpen,
}: {
  task: Task;
  failure: TaskFailure;
  onOpen: (task: Task) => void;
}) {
  const { isBusy, tryAgain } = useTryAgain(task.id);
  const title = task.title || "Untitled";
  const line = failedLine(failure);
  return (
    <li className="relative">
      <GaiaButton
        aria-label={`Open ${title}. ${line}`}
        variant="row"
        inset="none"
        onPress={() => onOpen(task)}
        className="absolute inset-0 h-full w-full min-w-0"
      />
      <div className="pointer-events-none relative flex items-center gap-3 px-2 py-2.5">
        <span className="flex size-7 shrink-0 items-center justify-center">
          <AlertCircleIcon className="size-5 text-danger" />
        </span>
        <div className="min-w-0 flex-1 text-sm leading-5">
          <p dir="auto" className="line-clamp-2 font-medium text-ink">
            {title}
          </p>
          <p dir="auto" className="line-clamp-3 text-ink-muted">
            {line}
          </p>
        </div>
        <GaiaButton
          size="sm"
          variant="default-soft"
          aria-label={`Try ${title} again`}
          isPending={isBusy}
          onPress={() => void tryAgain()}
          className="pointer-events-auto shrink-0 text-sm"
        >
          Try again
        </GaiaButton>
      </div>
    </li>
  );
}
