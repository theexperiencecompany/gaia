import type { ReplyKind } from "@shared/api/generated";

import { api } from "@/lib/api/typed";

/** The rest of the mail the Inbox desk keeps, and the replies GAIA may send by itself. */
export const inboxApi = {
  mail: () => api.get("/api/v1/inbox/mail", { silent: true }),

  /** Sorts what came since, at most once every few minutes. */
  sort: () => api.post("/api/v1/inbox/sort", { silent: true }),

  habits: () => api.get("/api/v1/inbox/reply-habits", { silent: true }),

  setHabit: (kind: ReplyKind, isAuto: boolean) =>
    api.put("/api/v1/inbox/reply-habits/{kind}", {
      path: { kind },
      body: { is_auto: isAuto },
    }),
};
