import type { TaskListQuery } from "@/features/tasks/model/taskModel.types";

export const taskKeys = {
  /** Prefix: every task query. */
  all: ["tasks"] as const,
  lists: ["tasks", "list"] as const,
  list: (query: TaskListQuery) => ["tasks", "list", query] as const,
  detail: (taskId: string) => ["tasks", "detail", taskId] as const,
  /** Not under the prefix: whoever holds a link has no other task to refresh with it. */
  askFile: (taskId: string, fileId: string) =>
    ["ask-file", taskId, fileId] as const,
  askFilePages: (taskId: string, fileId: string, most?: number) =>
    ["ask-file", taskId, fileId, "pages", most] as const,
  askTimes: (taskId: string) => ["ask-times", taskId] as const,
  askFaces: (taskId: string) => ["ask-faces", taskId] as const,
  ideas: ["task-ideas"] as const,
  askLink: (token: string) => ["ask-link", token] as const,
  inboxMail: ["inbox", "mail"] as const,
  replyHabits: ["inbox", "reply-habits"] as const,
  runs: (taskId: string) => ["tasks", "runs", taskId] as const,
};
