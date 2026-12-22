/**
 * One choreography per GAIA turn: every line lands in a single staggered
 * motion, the way a burst of texts arrives. Instant under reduced motion, in tests, and for a turn this
 * session already revealed (see `paceStore`).
 */

"use client";

import { useReducedMotion } from "motion/react";
import { useEffect } from "react";

import type { PartChoreography } from "@/features/chat/utils/messageBreakUtils";

import { selectPaceDone, usePaceStore } from "../state/paceStore";

/** How the lines of a turn land: the gap between them and how long each takes. */
export const LINE_CHOREOGRAPHY: PartChoreography = {
  staggerSeconds: 0.16,
  durationSeconds: 0.28,
};
/** Breathing room after the last line before the reply appears. */
const SETTLE_MS = 120;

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

/** Whether every line of the turn has landed. */
export function useTypedLines(
  lineCount: number,
  revealKey: string,
  /** History, not the live turn: never pace it, just record it as seen. */
  forceInstant = false,
): boolean {
  const alreadyDone = usePaceStore(selectPaceDone(revealKey));
  const markDone = usePaceStore((s) => s.markDone);
  const instant = useIsPaceInstant() || alreadyDone || forceInstant;

  useEffect(() => {
    if (instant) {
      if (!alreadyDone) markDone(revealKey);
      return;
    }
    const lastLineLandsMs =
      ((lineCount - 1) * LINE_CHOREOGRAPHY.staggerSeconds +
        LINE_CHOREOGRAPHY.durationSeconds) *
      1000;
    const timer = setTimeout(
      () => markDone(revealKey),
      lastLineLandsMs + SETTLE_MS,
    );
    return () => clearTimeout(timer);
  }, [instant, alreadyDone, markDone, revealKey, lineCount]);

  return instant;
}
