import { platformLinksOptions } from "@shared/settings/queries";
import { queryOptions } from "@tanstack/react-query";

import type { BotPlatform } from "@/config/botPlatforms";
import { api } from "@/lib/api/typed";

/** The chat apps linked to the user's account, and linking or unlinking one. */
export const platformLinksApi = {
  fetch: () => api.get("/api/v1/platform-links", { silent: true }),

  // An OAuth URL, a number to text, or manual instructions, depending on the platform.
  connect: (platform: BotPlatform, phone?: string) =>
    api.post("/api/v1/platform-links/{platform}/connect", {
      path: { platform },
      body: phone ? { phone } : {},
      silent: true,
    }),

  // A code from settings only links; onboarding's also carries the first conversation.
  mintCode: () =>
    api.post("/api/v1/platform-links/code", {
      query: { origin: "settings" },
      silent: true,
    }),

  disconnect: (platform: BotPlatform) =>
    api.delete("/api/v1/platform-links/{platform}", {
      path: { platform },
      silent: true,
    }),
};

export const platformLinksQuery = () =>
  queryOptions(platformLinksOptions(platformLinksApi));
