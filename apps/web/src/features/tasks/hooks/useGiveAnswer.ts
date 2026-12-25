"use client";

import type { TaskDetailResponse } from "@shared/api/generated";
import { useState } from "react";

import { HOLD_MS } from "@/features/tasks/constants";
import { useKeepTask, useTaskActions } from "@/features/tasks/hooks/useTasks";
import { toast } from "@/lib/toast";

/** Gives one answer at a time, and offers to take back what is still held. */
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

  const undo = async (takeBack: () => Promise<TaskDetailResponse[]>) => {
    try {
      const back = await takeBack();
      back.forEach(keep);
    } catch {
      await refresh();
    }
  };

  const offerUndo = (
    message: string,
    takeBack: () => Promise<TaskDetailResponse[]>,
  ) =>
    toast.success(message, {
      duration: HOLD_MS,
      isExpanded: true,
      dismissible: false,
      action: { label: "Undo", onClick: () => void undo(takeBack) },
    });

  return { isBusy, give, keep, refresh, offerUndo };
}
