import type { Mascot } from "@shared/api/generated";
import { api } from "@/lib/api/typed";

export const mascotApi = {
  /** Store the user's own GAIA whole; answers what was stored. */
  save: (mascot: Mascot) =>
    api.put("/api/v1/user/mascot", {
      body: mascot,
      errorMessage: "Your GAIA wasn't saved. Please try again.",
    }),
};
