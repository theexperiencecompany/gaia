import type { MascotActivity } from "./activity";

/** Where GAIA looks: each from -1 to 1 away from the middle; down is positive. */
export interface Gaze {
  x: number;
  y: number;
}

/** What GAIA is doing on screen, and where it looks. */
export interface Act {
  activity: MascotActivity;
  gaze: Gaze;
}
