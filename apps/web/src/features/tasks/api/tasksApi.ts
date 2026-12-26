import type {
  ChecklistItemUpdateRequest,
  TaskCreateRequest,
  TaskDecideRequest,
  TaskInsteadRequest,
  TaskRewriteRequest,
  TaskUpdateRequest,
} from "@shared/api/generated";

import type { TaskListQuery } from "@/features/tasks/model/taskModel.types";
import type { TriggerRequest } from "@/features/tasks/model/toRequest";
import { api } from "@/lib/api/typed";

const TASK = "/api/v1/tasks/{task_id}";
const ASK_FILE = `${TASK}/ask/files/{file_id}` as const;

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

  /** Has a watch look elsewhere: where you say, or the place GAIA found when you say nothing. */
  watchElsewhere: (taskId: string, where?: string) =>
    api.post(`${TASK}/ask/elsewhere`, {
      path: { task_id: taskId },
      body: { where: where ?? null },
    }),

  /** Has GAIA ask what you missed again, with what holds now. */
  askAgain: (taskId: string) =>
    api.post(`${TASK}/ask/again`, {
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

  /** Says what to do in place of what it stopped at: a yes with a change, or a no with something else. */
  instead: (taskId: string, body: TaskInsteadRequest) =>
    api.post(`${TASK}/ask/instead`, {
      path: { task_id: taskId },
      body,
    }),

  /** One of the files on what a task asks, whole; it opens while the task waits for an answer. */
  askFile: (taskId: string, fileId: string) =>
    api.blob(ASK_FILE, {
      path: { task_id: taskId, file_id: fileId },
      silent: true,
    }),

  /** The first pages of such a file, or the image it is, as pictures. */
  askFilePages: (taskId: string, fileId: string, most?: number) =>
    api.get(`${ASK_FILE}/pages`, {
      path: { task_id: taskId, file_id: fileId },
      query: { most },
      silent: true,
    }),

  /** Leaves out the mails that reached nobody; that finishes a task with nothing else left. */
  leaveOut: (taskId: string) =>
    api.post(`${TASK}/ask/leave-out`, {
      path: { task_id: taskId },
    }),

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
};
