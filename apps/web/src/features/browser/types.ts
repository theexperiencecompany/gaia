import type {
  BrowserLoginResponse,
  BrowserTaskResponse,
} from "@shared/api/generated";
import type { BrowserSessionStatus } from "@/types/features/browserTaskTypes";

export type BrowserTask = BrowserTaskResponse;
export type SavedBrowserLogin = BrowserLoginResponse;

/** Where a browser card's live browser is shown, and so what "open" does. */
export type LiveSurface =
  /** The side panel shows it: the card shows neither screen nor open action. */
  | { kind: "panel" }
  /** Desktop: inline in the card; "open" moves it into the side panel. */
  | { kind: "card"; openPanel: () => void }
  /** Inline in the card; "open" opens the live page in a new tab. */
  | { kind: "mobile" };

/** What every surface asks of a card's status. */
export interface BrowserCardPhase {
  /** The run's own status, or waiting on the user while a handoff is pending. */
  status: BrowserSessionStatus;
  /** The run is over: nothing left to watch or act on. */
  ended: boolean;
  /** The agent is driving (not ended, not waiting on the user). */
  working: boolean;
}

/** GAIA's pointer: x and y are fractions of the page (0 to 1). */
export interface LiveCursor {
  x: number;
  y: number;
}

/** A press GAIA made, where it happened, for as long as its ring plays; `clicks` counts presses. */
export interface LivePress extends LiveCursor {
  clicks: number;
}
