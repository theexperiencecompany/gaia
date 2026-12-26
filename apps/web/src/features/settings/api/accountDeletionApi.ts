import type { AccountDeletionApi } from "@shared/settings";
import { api } from "@/lib/api/typed";

/** Failures are shown by the dialog and the locked screen themselves. */
export const accountDeletionApi: AccountDeletionApi = {
  fetch: () => api.get("/api/v1/user/deletion", { silent: true }),
  request: () =>
    api.post("/api/v1/user/deletion", {
      body: { confirm: "DELETE" },
      silent: true,
    }),
  restore: () => api.delete("/api/v1/user/deletion", { silent: true }),
};
