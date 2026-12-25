import type { LinkAnswerRequest } from "@shared/api/generated";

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
};
