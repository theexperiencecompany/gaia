"use client";

import { useQuery } from "@tanstack/react-query";

import { taskKeys } from "@/features/tasks/api/queryKeys";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import type { Task } from "@/features/tasks/model/taskModel.types";

/** What GAIA sets up by itself is there from the first minute; with more than this on the page, the user made one. */
const SET_UP_BY_GAIA_MAX = 3;

/** Ready-made tasks to start with; the server has some only for whoever gave GAIA nothing to do yet. */
export function useIdeas(tasks: Task[], isWanted: boolean) {
  const isNew = isWanted && tasks.length <= SET_UP_BY_GAIA_MAX;
  const { data } = useQuery({
    queryKey: taskKeys.ideas,
    queryFn: tasksApi.ideas,
    enabled: isNew,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });
  return isNew ? (data ?? []) : [];
}
