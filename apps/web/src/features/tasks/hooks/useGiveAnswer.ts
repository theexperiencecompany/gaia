"use client";

import { useState } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import { useKeepTask, useTaskActions } from "@/features/tasks/hooks/useTasks";
import { toast } from "@/lib/toast";

/** A mail you said yes to is held this long, as the server holds it, so you can take it back. */
const HOLD_MS = 8_000;

/** Gives one answer at a time, and offers to take back mail that is still held. */
export function useGiveAnswer(onAnswered?: () => void) {
  const keep = useKeepTask();
  const { refresh } = useTaskActions();
  const [isBusy, setIsBusy] = useState(false);

  /** The API client says why an answer is refused, and the page then shows what is true. */
  const give = async (answer: () => Promise<unknown>) => {
    if (isBusy) return;
    setIsBusy(true);
    try {
      await answer();
      onAnswered?.();
    } catch {
      await refresh();
    } finally {
      setIsBusy(false);
    }
  };

  const takeBack = async (taskIds: string[]) => {
    try {
      const back = await Promise.all(
        taskIds.map((id) => tasksApi.takeBack(id)),
      );
      back.forEach(keep);
    } catch {
      await refresh();
    }
  };

  const offerUndo = (message: string, taskIds: string[]) =>
    toast.success(message, {
      duration: HOLD_MS,
      isExpanded: true,
      dismissible: false,
      action: { label: "Undo", onClick: () => void takeBack(taskIds) },
    });

  return { isBusy, give, keep, refresh, offerUndo };
}
