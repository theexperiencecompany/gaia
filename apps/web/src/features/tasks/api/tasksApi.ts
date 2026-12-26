import type {
  ChecklistItemUpdateRequest,
  LinkAnswerRequest,
  TaskCreateRequest,
  TaskRewriteRequest,
  TaskUpdateRequest,
} from "@shared/api/generated";

import type { TaskListQuery } from "@/features/tasks/model/taskModel.types";
import type { TriggerRequest } from "@/features/tasks/model/toRequest";
import { api } from "@/lib/api/typed";

const TASK = "/api/v1/tasks/{task_id}";

export const tasksApi = {
  list: ({ search, includeDone }: TaskListQuery, doneBefore?: string) =>
    api.get("/api/v1/tasks", {
      query: {
        search: search || undefined,
        include_done: includeDone,
        done_before: doneBefore,
      },
      silent: true,
    }),

  get: (taskId: string) =>
    api.get(TASK, { path: { task_id: taskId }, silent: true }),

  create: (body: TaskCreateRequest) =>
    api.post("/api/v1/tasks", {
      body,
    }),

  update: (taskId: string, body: TaskUpdateRequest) =>
    api.patch(TASK, {
      path: { task_id: taskId },
      body,
    }),

  /** Says that a failed run was seen. Nobody asked for it, so nobody hears when it fails. */
  markSeen: (taskId: string, runId: string) =>
    api.patch(TASK, {
      path: { task_id: taskId },
      body: { seen_run_id: runId },
      silent: true,
    }),

  remove: (taskId: string) =>
    api.delete(TASK, {
      path: { task_id: taskId },
    }),

  run: (taskId: string) =>
    api.post(`${TASK}/runs`, {
      path: { task_id: taskId },
    }),

  runs: (taskId: string, before?: string) =>
    api.get(`${TASK}/runs`, {
      path: { task_id: taskId },
      query: { before },
      silent: true,
    }),

  reset: (taskId: string) =>
    api.post(`${TASK}/reset`, {
      path: { task_id: taskId },
    }),

  /** Answers what a task asks; "undo" takes back an answer that is still held. */
  answerAsk: (taskId: string, body: LinkAnswerRequest) =>
    api.post(`${TASK}/ask`, {
      path: { task_id: taskId },
      body,
    }),

  /** Changes one text GAIA wrote the way you say; nothing is sent. Whoever asked says when it fails. */
  rewrite: (taskId: string, body: TaskRewriteRequest) =>
    api.post(`${TASK}/ask/rewrite`, {
      path: { task_id: taskId },
      body,
      silent: true,
    }),

  openChat: (taskId: string) =>
    api.post(`${TASK}/conversation`, {
      path: { task_id: taskId },
    }),

  addTrigger: (taskId: string, body: TriggerRequest) =>
    api.post(`${TASK}/triggers`, {
      path: { task_id: taskId },
      body,
    }),

  replaceTrigger: (taskId: string, triggerId: string, body: TriggerRequest) =>
    api.put(`${TASK}/triggers/{trigger_id}`, {
      path: { task_id: taskId, trigger_id: triggerId },
      body,
    }),

  removeTrigger: (taskId: string, triggerId: string) =>
    api.delete(`${TASK}/triggers/{trigger_id}`, {
      path: { task_id: taskId, trigger_id: triggerId },
    }),

  addChecklistItem: (taskId: string, title: string) =>
    api.post(`${TASK}/checklist`, {
      path: { task_id: taskId },
      body: { title },
    }),

  editChecklistItem: (
    taskId: string,
    itemId: string,
    body: ChecklistItemUpdateRequest,
  ) =>
    api.patch(`${TASK}/checklist/{item_id}`, {
      path: { task_id: taskId, item_id: itemId },
      body,
    }),

  removeChecklistItem: (taskId: string, itemId: string) =>
    api.delete(`${TASK}/checklist/{item_id}`, {
      path: { task_id: taskId, item_id: itemId },
    }),

  /** Reads "tell me when ..." as a watch to confirm; it looks at the source once before answering. */
  readWatch: (sentence: string) =>
    api.post("/api/v1/tasks/watch", {
      body: { sentence },
    }),
};
