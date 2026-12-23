"use client";

import {
  type TypingPhase,
  useTypedLines as usePacedLines,
} from "@shared/onboarding/hooks/useTypedLines";
import {
  selectPaceDone,
  usePaceStore,
} from "@shared/onboarding/state/paceStore";
import { useReducedMotion } from "motion/react";

const INSTANT = process.env.NODE_ENV === "test";

/** Reveals are skipped outright under reduced motion and in tests. */
function useIsPaceInstant(): boolean {
  const reducedMotion = useReducedMotion();
  return INSTANT || !!reducedMotion;
}

/** Whether GAIA has finished "typing" the turn with this key — true at once
 * wherever pacing is off, so replies never wait on a reveal that won't run. */
export function usePaceDone(revealKey: string): boolean {
  const instant = useIsPaceInstant();
  const done = usePaceStore(selectPaceDone(revealKey));
  return instant || done;
}

export function useTypedLines(
  lineCount: number,
  revealKey: string,
  /** History, not the live turn: never pace it, just record it as seen. */
  forceInstant = false,
): TypingPhase {
  const instant = useIsPaceInstant();
  return usePacedLines(lineCount, revealKey, instant || forceInstant);
}
