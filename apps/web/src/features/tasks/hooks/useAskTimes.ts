"use client";

import { useQuery } from "@tanstack/react-query";
import { useContext } from "react";

import { askLinkApi } from "@/features/tasks/api/askLinkApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { AskTokenContext } from "@/features/tasks/hooks/useAskFiles";

/** A calendar can change while the card is open, but not from one press to the next. */
const STALE_MS = 60_000;

/** When you are free for what a task asks a time for, read from your calendar once it is wanted. */
export function useAskTimes(taskId: string, isWanted: boolean) {
  const token = useContext(AskTokenContext);
  return useQuery({
    queryKey: taskKeys.askTimes(taskId),
    queryFn: () =>
      token === undefined
        ? tasksApi.askTimes(taskId)
        : askLinkApi.times(token, taskId),
    enabled: isWanted,
    staleTime: STALE_MS,
    retry: false,
  });
}
