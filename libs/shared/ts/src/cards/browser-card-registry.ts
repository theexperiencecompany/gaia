import { create } from "zustand";
import { devtools } from "zustand/middleware";
import type { BrowserCardPhase } from "./browser-task";

/**
 * One entry per mounted browser card: the browser sessions its run touched, when
 * the card was emitted and the status it reports. A later run that picks up a
 * browser an earlier run left waiting on the user reports the same session, so
 * the older card can show the newest status instead of a "waiting on you" that
 * no longer holds. Which run is later comes from the cards' own timestamps, never
 * from mount order, which a history reload or a virtualized list scrambles.
 */
export interface BrowserCardEntry {
  /** The card's identity (FoldedBrowserTask.cardId): the side panel is held by it. */
  cardId: string | undefined;
  /** When the card was last emitted to, in epoch ms; 0 for a card with no timestamp. */
  emittedAt: number;
  sessionIds: readonly string[];
  phase: BrowserCardPhase;
}

interface BrowserCardRegistryState {
  entries: Record<string, BrowserCardEntry>;
  publish: (key: string, entry: BrowserCardEntry) => void;
  withdraw: (key: string) => void;
}

/** A card's emission time in epoch ms; a missing or unreadable stamp sorts oldest. */
export function emittedAtMs(timestamp: string | null | undefined): number {
  const ms = timestamp ? Date.parse(timestamp) : Number.NaN;
  return Number.isNaN(ms) ? 0 : ms;
}

export const useBrowserCardRegistry = create<BrowserCardRegistryState>()(
  devtools(
    (set) => ({
      entries: {},
      publish: (key, entry) =>
        set(
          (state) => ({ entries: { ...state.entries, [key]: entry } }),
          false,
          "browserCardRegistry/publish",
        ),
      withdraw: (key) =>
        set(
          (state) => {
            const { [key]: _gone, ...entries } = state.entries;
            return { entries };
          },
          false,
          "browserCardRegistry/withdraw",
        ),
    }),
    { name: "browserCardRegistry-store" },
  ),
);

/** The newest card emitted after this one on any of its sessions, or null when this card is the newest. */
export function selectLaterRun(
  state: BrowserCardRegistryState,
  key: string,
): BrowserCardEntry | null {
  const own = state.entries[key];
  if (!own) return null;
  const ownSessions = new Set(own.sessionIds);
  let later: BrowserCardEntry | null = null;
  for (const [otherKey, entry] of Object.entries(state.entries)) {
    if (otherKey === key || entry.emittedAt <= own.emittedAt) continue;
    if (!entry.sessionIds.some((id) => ownSessions.has(id))) continue;
    if (!later || entry.emittedAt > later.emittedAt) later = entry;
  }
  return later;
}
