import type {
  ChecklistItemUpdateRequest,
  TaskCreateRequest,
  TaskDecideRequest,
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

  answer: (taskId: string, text: string) =>
    api.post(`${TASK}/answer`, {
      path: { task_id: taskId },
      body: { text },
    }),

  /** Takes that answer back while it is still held. */
  takeBackAnswer: (taskId: string) =>
    api.delete(`${TASK}/answer`, {
      path: { task_id: taskId },
    }),

  /** Says yes to the mail a task has ready; words are the user's own, when they changed it. */
  sendDraft: (taskId: string, words?: string) =>
    api.post(`${TASK}/ask/send`, {
      path: { task_id: taskId },
      body: { words },
    }),

  /** Takes that yes back while the mail is still held. */
  takeBack: (taskId: string) =>
    api.delete(`${TASK}/ask/send`, {
      path: { task_id: taskId },
    }),

  /** Says that what a finished task made was read. */
  markRead: (taskId: string) =>
    api.post(`${TASK}/ask/read`, {
      path: { task_id: taskId },
    }),

  askTomorrow: (taskId: string) =>
    api.post(`${TASK}/ask/tomorrow`, {
      path: { task_id: taskId },
    }),

  /** Says yes or no to what a task stopped at; words are the user's own, for the one thing it says. */
  decide: (taskId: string, body: TaskDecideRequest) =>
    api.post(`${TASK}/ask/decide`, {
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

  /** Says yes to one action with a change, which GAIA makes before it does it. */
  allowWithChange: async (approvalId: string, change: string) => {
    const { success } = await api.post(
      "/api/v1/approvals/{approval_id}/decision",
      {
        path: { approval_id: approvalId },
        body: { decision: "approve", feedback: change },
      },
    );
    if (!success) throw new Error("This was answered already");
  },

  /** Takes that yes or no back while it is still held. */
  takeBackDecision: (taskId: string) =>
    api.delete(`${TASK}/ask/decide`, {
      path: { task_id: taskId },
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

  publish: (taskId: string) =>
    api.put(`${TASK}/template`, {
      path: { task_id: taskId },
    }),

  unpublish: (taskId: string) =>
    api.delete(`${TASK}/template`, {
      path: { task_id: taskId },
    }),
};
