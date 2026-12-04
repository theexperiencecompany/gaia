import { create } from "zustand";
import { devtools } from "zustand/middleware";
import type { BrowserCardPhase } from "../types";

/**
 * One entry per mounted browser card: the browser sessions its run touched and
 * the status it reports. A later run that picks up a browser an earlier run left
 * waiting on the user reports the same session, so the older card can show the
 * newest status instead of a "waiting on you" that no longer holds.
 */
interface BrowserCardEntry {
  /** Claim order: a card keeps its place for as long as it stays mounted. */
  seq: number;
  sessionIds: readonly string[];
  phase: BrowserCardPhase;
}

interface BrowserCardRegistryState {
  nextSeq: number;
  entries: Record<string, BrowserCardEntry>;
  publish: (
    key: string,
    sessionIds: readonly string[],
    phase: BrowserCardPhase,
  ) => void;
  withdraw: (key: string) => void;
}

export const useBrowserCardRegistry = create<BrowserCardRegistryState>()(
  devtools(
    (set) => ({
      nextSeq: 0,
      entries: {},
      publish: (key, sessionIds, phase) =>
        set(
          (state) => ({
            nextSeq: state.entries[key] ? state.nextSeq : state.nextSeq + 1,
            entries: {
              ...state.entries,
              [key]: {
                seq: state.entries[key]?.seq ?? state.nextSeq,
                sessionIds,
                phase,
              },
            },
          }),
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

/** The phase of the newest later card on any of these sessions, or null when this card is the newest. */
export function selectLaterRunPhase(
  state: BrowserCardRegistryState,
  key: string,
): BrowserCardPhase | null {
  const own = state.entries[key];
  if (!own) return null;
  let later: BrowserCardEntry | null = null;
  for (const [otherKey, entry] of Object.entries(state.entries)) {
    if (otherKey === key || entry.seq < own.seq) continue;
    if (!entry.sessionIds.some((id) => own.sessionIds.includes(id))) continue;
    if (!later || entry.seq > later.seq) later = entry;
  }
  return later?.phase ?? null;
}
