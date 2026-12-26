"use client";

import type { TaskDetailResponse } from "@shared/api/generated";

import { useKeepTask, useTaskActions } from "@/features/tasks/hooks/useTasks";

/** Takes something back and shows the tasks as they are then; too late, and the page shows what is true. */
export function useTakeBack() {
  const keep = useKeepTask();
  const { refresh } = useTaskActions();
  return async (takeBack: () => Promise<TaskDetailResponse[]>) => {
    try {
      const back = await takeBack();
      back.forEach(keep);
    } catch {
      await refresh();
    }
  };
}
