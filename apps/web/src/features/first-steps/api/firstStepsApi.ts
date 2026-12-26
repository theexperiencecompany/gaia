import { api } from "@/lib/api/typed";

export const firstStepsApi = {
  // Every `done` flag is derived server-side; there is no endpoint to set one.
  // Refetched on a timer and on every navigation, so never a user action.
  fetch: () =>
    api.get("/api/v1/user/first-steps/phone", {
      silent: true,
      background: true,
    }),
};
