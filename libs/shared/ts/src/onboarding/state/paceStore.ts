/**
 * Which paced GAIA turns have finished "typing" this session. Keyed by turn
 * (`q-1`, `q-2`, `payment`, `platform`) so a re-render, a stage bounce or the
 * transcript re-deriving never replays a reveal, while a restart wipes it so
 * the wizard is paced again from the top.
 */

import { create } from "zustand";

interface PaceState {
  done: Record<string, true>;
  /** The screen the pacing was last set up for, so it knows when it may be drawn. */
  preparedFor: string | null;
  markDone: (key: string) => void;
  reset: () => void;
  /** Starts a screen's pacing afresh, with these turns already said. */
  prepare: (screen: string, said: readonly string[]) => void;
}

export const usePaceStore = create<PaceState>((set) => ({
  done: {},
  preparedFor: null,
  markDone: (key) =>
    set((s) => (s.done[key] ? s : { done: { ...s.done, [key]: true } })),
  reset: () => set({ done: {} }),
  prepare: (screen, said) =>
    set({
      done: Object.fromEntries(said.map((key) => [key, true] as const)),
      preparedFor: screen,
    }),
}));

export const questionRevealKey = (questionId: string) => `q-${questionId}`;

export const selectPaceDone = (key: string) => (s: PaceState) => !!s.done[key];
