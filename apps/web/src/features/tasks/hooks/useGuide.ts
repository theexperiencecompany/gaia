"use client";

import { useState } from "react";

import { TASKS_SINCE } from "@/features/tasks/constants";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { useStoredFlag } from "@/hooks/ui/useStoredFlag";

const SEEN_KEY = "tasks:guide-seen";

/** Whether the guide plays: by itself once for whoever knew Todos and Workflows, and whenever it is asked for. */
export function useGuide(tasks: Task[]) {
  const [isSeen, markSeen] = useStoredFlag(SEEN_KEY);
  const [isAsked, setIsAsked] = useState(false);
  const hadThemBefore = tasks.some(
    ({ createdAt }) => Date.parse(createdAt) < Date.parse(TASKS_SINCE),
  );
  return {
    hadThemBefore,
    isOpen: isAsked || (hadThemBefore && !isSeen),
    open: () => setIsAsked(true),
    close: () => {
      setIsAsked(false);
      markSeen();
    },
  };
}
