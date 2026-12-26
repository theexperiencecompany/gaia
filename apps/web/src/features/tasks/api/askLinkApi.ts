import type {
  LinkAnswerRequest,
  TaskRewriteRequest,
} from "@shared/api/generated";

import { api } from "@/lib/api/typed";

const LINK = "/api/v1/asks/link";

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

  /** Changes one text on a card the way they say; nothing is sent. Whoever asked says when it fails. */
  rewrite: (token: string, taskId: string, body: TaskRewriteRequest) =>
    api.post(`${LINK}/{task_id}/rewrite`, {
      header: { "x-gaia-ask-link": token },
      path: { task_id: taskId },
      body,
      silent: true,
    }),
};
