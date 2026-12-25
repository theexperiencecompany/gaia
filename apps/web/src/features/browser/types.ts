import type {
  BrowserLoginResponse,
  BrowserTaskResponse,
} from "@shared/api/generated";

export type BrowserTask = BrowserTaskResponse;
export type SavedBrowserLogin = BrowserLoginResponse;

/** GAIA's pointer: x and y are fractions of the page (0 to 1). */
export interface LiveCursor {
  x: number;
  y: number;
}

/** A press, GAIA's or the user's, where it happened, for as long as its ring plays; `clicks` counts them. */
export interface LivePress extends LiveCursor {
  clicks: number;
}
