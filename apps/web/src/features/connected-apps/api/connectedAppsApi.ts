import type { ConnectedAppAccess } from "@shared/api/generated";
import { api } from "@/lib/api/typed";

export const connectedAppsApi = {
  // An expired request is a page state, not a toast.
  getConsentPrompt: (requestId: string) =>
    api.get("/api/v1/connected-apps/consent/{request_id}", {
      path: { request_id: requestId },
      silent: true,
    }),

  approve: (requestId: string, access: ConnectedAppAccess) =>
    api.post("/api/v1/connected-apps/approve", {
      body: { request_id: requestId, access },
      errorMessage: "Could not connect this app",
    }),

  decline: (requestId: string) =>
    api.post("/api/v1/connected-apps/consent/{request_id}/decline", {
      path: { request_id: requestId },
      errorMessage: "Could not decline this request",
    }),

  list: () => api.get("/api/v1/connected-apps/grants"),

  makeReadOnly: (grantId: string) =>
    api.patch("/api/v1/connected-apps/grants/{grant_id}", {
      path: { grant_id: grantId },
      body: { access: "read" },
      successMessage: "Access changed to read only",
      errorMessage: "Could not change this app's access",
    }),

  disconnect: (grantId: string) =>
    api.delete("/api/v1/connected-apps/grants/{grant_id}", {
      path: { grant_id: grantId },
      successMessage: "App disconnected",
      errorMessage: "Could not disconnect this app",
    }),
};
