"use client";

import { useEffect, useMemo } from "react";

import { useTask } from "@/features/tasks/hooks/useTasks";
import { type AskEnding, endingOf } from "@/features/tasks/model/askEnding";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

/** How an ask ended that stopped waiting while its page is open; unset while it waits, and until the server has said. */
export function useAskEnding(
  task: AskingTask,
  /** When it was seen to wait no more (epoch ms). */
  endedAt: number | undefined,
): AskEnding | undefined {
  const isOver = endedAt !== undefined;
  const {
    task: now,
    readAt,
    refetch,
    error,
  } = useTask(isOver ? task.id : undefined);
  // What was read of it before says nothing of how it ended.
  useEffect(() => {
    if (isOver) void refetch({ cancelRefetch: false });
  }, [isOver, refetch]);
  const isKnown = isOver && (readAt >= endedAt || error !== null);
  return useMemo(
    () => (isKnown ? endingOf(task, now, endedAt) : undefined),
    [isKnown, task, now, endedAt],
  );
}
