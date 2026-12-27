"use client";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useGiveAnswer } from "@/features/tasks/hooks/useGiveAnswer";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** Keeps or closes tasks nobody touched for weeks; what is closed can be taken back at once. */
export function useTidyTasks() {
  const { isBusy, give, refresh, offerUndo } = useGiveAnswer();
  const settle = (tasks: Task[], isKept: boolean) => {
    const ids = tasks.map(({ id }) => id);
    return give(async () => {
      await tasksApi.tidy({ task_ids: ids, is_kept: isKept });
      await refresh();
      if (isKept) return;
      offerUndo(
        ids.length === 1 ? "Closed" : `Closed ${ids.length} tasks`,
        () =>
          Promise.all(ids.map((id) => tasksApi.update(id, { is_done: false }))),
      );
    });
  };
  return {
    isBusy,
    keep: (tasks: Task[]) => void settle(tasks, true),
    close: (tasks: Task[]) => void settle(tasks, false),
  };
}
