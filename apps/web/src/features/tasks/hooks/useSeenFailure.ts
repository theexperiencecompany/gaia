"use client";

import { useEffect } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useKeepTask } from "@/features/tasks/hooks/useTasks";
import type { Task } from "@/features/tasks/model/taskModel.types";

/**
 * Opening a failed task's page is having seen it, so the list stops pointing at it once GAIA goes on
 * by itself. One GAIA stopped at keeps its mark until it is set going again.
 */
export function useSeenFailure({ id, failure }: Pick<Task, "id" | "failure">) {
  const keep = useKeepTask();
  const seenId =
    failure?.is_unseen && failure.after !== "stopped"
      ? failure.run_id
      : undefined;
  useEffect(() => {
    if (!seenId) return;
    // Not told, it is only pointed at once more.
    tasksApi
      .markSeen(id, seenId)
      .then(keep)
      .catch(() => undefined);
  }, [id, seenId, keep]);
}
