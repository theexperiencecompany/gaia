"use client";

import type { TaskDetailResponse } from "@shared/api/generated";
import { useState } from "react";

import { HOLD_MS } from "@/features/tasks/constants";
import { useTakeBack } from "@/features/tasks/hooks/useTakeBack";
import { useKeepTask, useTaskActions } from "@/features/tasks/hooks/useTasks";
import { useUndoStore } from "@/features/tasks/stores/undoStore";
import { toast } from "@/lib/toast";

/** Gives one answer at a time, and offers to take back what is still held. */
export function useGiveAnswer(onAnswered?: () => void) {
  const keep = useKeepTask();
  const { refresh } = useTaskActions();
  const undo = useTakeBack();
  const [isBusy, setIsBusy] = useState(false);

  /** Whether the server took it. The API client says why one is refused, and the page then shows what is true. */
  const give = async (
    answer: () => Promise<unknown>,
    /** False when the ask still wants something after it. */
    { isAll } = { isAll: true },
  ): Promise<boolean> => {
    if (isBusy) return false;
    setIsBusy(true);
    try {
      await answer();
      if (isAll) onAnswered?.();
      return true;
    } catch {
      await refresh();
      return false;
    } finally {
      setIsBusy(false);
    }
  };

  const offerUndo = (
    message: string,
    takeBack: () => Promise<TaskDetailResponse[]>,
  ) => {
    const { bars, offer } = useUndoStore.getState();
    if (bars > 0) {
      offer({ message, takeBack });
      return;
    }
    // In a chat there is no bar, so it says so itself.
    toast.success(message, {
      duration: HOLD_MS,
      isExpanded: true,
      dismissible: false,
      action: { label: "Undo", onClick: () => void undo(takeBack) },
    });
  };

  return { isBusy, give, keep, refresh, offerUndo };
}
