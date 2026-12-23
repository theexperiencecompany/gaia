import type { TaskListQuery } from "@/features/tasks/model/taskModel.types";

export const taskKeys = {
  /** Prefix: every task query. */
  all: ["tasks"] as const,
  lists: ["tasks", "list"] as const,
  list: (query: TaskListQuery) => ["tasks", "list", query] as const,
  detail: (taskId: string) => ["tasks", "detail", taskId] as const,
  runs: (taskId: string) => ["tasks", "runs", taskId] as const,
};
