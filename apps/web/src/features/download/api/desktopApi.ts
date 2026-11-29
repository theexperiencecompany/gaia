import { api } from "@/lib/api/typed";

export const desktopApi = {
  // Fired on page load by every download button; a failure falls back to the GitHub releases list.
  getLatestRelease: () =>
    api.get("/api/v1/desktop/releases/latest", { silent: true }),
};
