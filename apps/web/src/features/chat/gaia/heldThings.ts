import type { MascotState } from "@shared/mascot/activity";

/** What GAIA has with it on a new chat, by the act it comes with, as its menu names it. */
export const HELD_THINGS: Partial<Record<MascotState, string>> = {
  morningBrief: "Coffee",
  reading: "Book",
  scheduling: "Calendar",
  reminding: "Bell",
  email: "Letter",
  celebrating: "Party poppers",
};
