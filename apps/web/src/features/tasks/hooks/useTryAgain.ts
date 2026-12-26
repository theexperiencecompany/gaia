"use client";

import { useState } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useTaskActions } from "@/features/tasks/hooks/useTasks";

/** Has GAIA do a failed task again, from its row. */
export function useTryAgain(taskId: string) {
  const { keep, refresh } = useTaskActions();
  const [isBusy, setIsBusy] = useState(false);
  const tryAgain = async () => {
    setIsBusy(true);
    try {
      keep(await tasksApi.run(taskId));
    } catch {
      // The API client has said why; the row shows what is true.
      await refresh();
    } finally {
      setIsBusy(false);
    }
  };
  return { isBusy, tryAgain };
}
