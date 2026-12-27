import type {
  ChecklistItemUpdateRequest,
  LinkAnswerRequest,
  TaskCreateRequest,
  TaskRewriteRequest,
  TaskTidyRequest,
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

  /** Answers what a task asks; "undo" takes back an answer that is still held. */
  /** Keeps or closes what nobody touched for weeks. */
  tidy: (body: TaskTidyRequest) => api.post("/api/v1/tasks/tidy", { body }),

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

  /** The times you are free at that would answer what a task asks. */
  askTimes: (taskId: string) =>
    api.get(`${TASK}/ask/times`, { path: { task_id: taskId }, silent: true }),

  /** What the people of an ask look like, by their address. */
  askFaces: (taskId: string) =>
    api.get(`${TASK}/ask/faces`, { path: { task_id: taskId }, silent: true }),

  /** A few templates that fit the apps you connected, for a page with nothing on it. */
  ideas: () => api.get("/api/v1/tasks/ideas", { silent: true }),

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
