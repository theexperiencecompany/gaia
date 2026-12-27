"use client";

import type {
  TaskDetailResponse,
  TaskListResponse,
} from "@shared/api/generated";
import {
  type InfiniteData,
  keepPreviousData,
  type QueryClient,
  skipToken,
  useInfiniteQuery,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useCallback, useMemo } from "react";

import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import type {
  Task,
  TaskListQuery,
} from "@/features/tasks/model/taskModel.types";
import { toRun, toTask } from "@/features/tasks/model/toTask";

/** The socket says when a task changed; this only covers a message that never came. */
const STALE_MS = 60_000;
/** A run that is going shows its end within this, socket or not. */
const RUNNING_REFETCH_MS = 15_000;
/** How often it says how far it is while GAIA goes through what you said yes to. */
const CARRYING_OUT_REFETCH_MS = 2_000;

type TaskPages = InfiniteData<TaskListResponse, string | undefined>;

/** The page's tasks: everything open, and as far back through the finished ones as asked. */
export function useTasks(query: TaskListQuery) {
  // Someone signed out has no tasks to ask for.
  const isSignedIn = Boolean(useCurrentUser()?.user_id);
  const list = useInfiniteQuery({
    queryKey: taskKeys.list(query),
    queryFn: ({ pageParam }) => tasksApi.list(query, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) =>
      page.has_more
        ? (page.tasks.at(-1)?.completed_at ?? undefined)
        : undefined,
    placeholderData: keepPreviousData,
    staleTime: STALE_MS,
    enabled: isSignedIn,
    refetchInterval: ({ state }) =>
      state.data?.pages.some((page) =>
        page.tasks.some(({ carrying_out }) => carrying_out),
      )
        ? CARRYING_OUT_REFETCH_MS
        : false,
  });
  const tasks = useMemo((): Task[] => {
    const rows = list.data?.pages.flatMap((page) => page.tasks) ?? [];
    const titles = new Map(rows.map((row) => [row.id, row.title]));
    return rows.map((row) => toTask(row, (id) => titles.get(id)));
  }, [list.data]);
  return {
    ...list,
    tasks,
    usageBackAt: list.data?.pages[0]?.usage_back_at ?? undefined,
  };
}

/** One task with everything its page shows; the row it was opened from stands in until it arrives. */
export function useTask(taskId: string | undefined, row?: Task) {
  const detail = useQuery({
    queryKey: taskKeys.detail(taskId ?? ""),
    queryFn: taskId ? () => tasksApi.get(taskId) : skipToken,
    staleTime: STALE_MS,
    refetchInterval: ({ state }) => {
      if (state.data?.carrying_out) return CARRYING_OUT_REFETCH_MS;
      return state.data?.state === "running" || state.data?.ask?.asked_back
        ? RUNNING_REFETCH_MS
        : false;
    },
  });
  const task = useMemo(
    () => (detail.data ? toTask(detail.data) : row),
    [detail.data, row],
  );
  return {
    task,
    isLoaded: detail.data !== undefined,
    readAt: detail.dataUpdatedAt,
    refetch: detail.refetch,
    error: detail.error,
  };
}

/** What GAIA did for a task, newest first. */
export function useTaskRuns(taskId: string, isEnabled: boolean) {
  const runs = useInfiniteQuery({
    queryKey: taskKeys.runs(taskId),
    queryFn: ({ pageParam }) => tasksApi.runs(taskId, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_before ?? undefined,
    staleTime: STALE_MS,
    enabled: isEnabled,
  });
  return {
    ...runs,
    runs: useMemo(
      () => runs.data?.pages.flatMap((page) => page.runs.map(toRun)) ?? [],
      [runs.data],
    ),
  };
}

const patchRows = (
  queryClient: QueryClient,
  edit: (tasks: TaskListResponse["tasks"]) => TaskListResponse["tasks"],
) =>
  queryClient.setQueriesData<TaskPages>(
    { queryKey: taskKeys.lists },
    (list) =>
      list && {
        ...list,
        pages: list.pages.map((page) => ({ ...page, tasks: edit(page.tasks) })),
      },
  );

/** Keeps what the server answered: the opened task, its row, and everything a change of it can move. */
export function useKeepTask() {
  const queryClient = useQueryClient();
  return useCallback(
    (task: TaskDetailResponse) => {
      queryClient.setQueryData(taskKeys.detail(task.id), task);
      patchRows(queryClient, (rows) =>
        rows.map((row) => (row.id === task.id ? task : row)),
      );
      void queryClient.invalidateQueries({ queryKey: taskKeys.lists });
      void queryClient.invalidateQueries({ queryKey: taskKeys.runs(task.id) });
      if (task.parent_id)
        void queryClient.invalidateQueries({
          queryKey: taskKeys.detail(task.parent_id),
        });
    },
    [queryClient],
  );
}

/** The list's own actions: a tick shows at once, and goes back if the server refuses it. */
export function useTaskActions() {
  const queryClient = useQueryClient();
  const keep = useKeepTask();

  const refresh = useCallback(
    () => queryClient.invalidateQueries({ queryKey: taskKeys.all }),
    [queryClient],
  );

  const toggleDone = useCallback(
    async (task: Pick<Task, "id" | "state">) => {
      const isDone = task.state !== "done";
      patchRows(queryClient, (rows) =>
        rows.map((row) =>
          row.id === task.id
            ? {
                ...row,
                state: isDone ? "done" : "open",
                completed_at: isDone ? new Date().toISOString() : null,
              }
            : row,
        ),
      );
      try {
        keep(await tasksApi.update(task.id, { is_done: isDone }));
      } catch {
        // The API client has said why; the row goes back to what is true.
        await refresh();
      }
    },
    [queryClient, keep, refresh],
  );

  const remove = useCallback(
    async (task: Pick<Task, "id">) => {
      await tasksApi.remove(task.id);
      patchRows(queryClient, (rows) =>
        rows.filter((row) => row.id !== task.id && row.parent_id !== task.id),
      );
      queryClient.removeQueries({ queryKey: taskKeys.detail(task.id) });
      await refresh();
    },
    [queryClient, refresh],
  );

  return { toggleDone, remove, refresh, keep };
}
