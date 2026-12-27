import type {
  LinkAnswerRequest,
  TaskRewriteRequest,
} from "@shared/api/generated";

import { api } from "@/lib/api/typed";

const LINK = "/api/v1/asks/link";
const FILE = `${LINK}/{task_id}/files/{file_id}` as const;

/** What waits for the user, for whoever holds the token from a message; no sign-in goes with it. */
export const askLinkApi = {
  list: (token: string) =>
    api.get(LINK, { header: { "x-gaia-ask-link": token }, silent: true }),

  answer: (token: string, taskId: string, body: LinkAnswerRequest) =>
    api.post(`${LINK}/{task_id}`, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId },
      body,
    }),

  /** The times you are free at that would answer the card. */
  times: (token: string, taskId: string) =>
    api.get(`${LINK}/{task_id}/times`, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId },
      silent: true,
    }),

  /** What the people on a card look like, by their address. */
  faces: (token: string, taskId: string) =>
    api.get(`${LINK}/{task_id}/faces`, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId },
      silent: true,
    }),

  /** One of the files on a card, whole; it opens while the card waits for an answer. */
  file: (token: string, taskId: string, fileId: string) =>
    api.blob(FILE, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId, file_id: fileId },
      silent: true,
    }),

  /** The first pages of such a file, or the image it is, as pictures. */
  filePages: (token: string, taskId: string, fileId: string, most?: number) =>
    api.get(`${FILE}/pages`, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId, file_id: fileId },
      query: { most },
      silent: true,
    }),

  /** Changes one text on a card the way they say; nothing is sent. Whoever asked says when it fails. */
  rewrite: (token: string, taskId: string, body: TaskRewriteRequest) =>
    api.post(`${LINK}/{task_id}/rewrite`, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId },
      body,
      silent: true,
    }),
};
