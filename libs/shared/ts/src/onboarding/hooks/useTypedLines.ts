/**
 * One choreography per GAIA turn: the typing dots show for a beat, then every
 * line of the turn lands in a single staggered motion, the way a burst of
 * texts arrives. Instant under reduced motion, in tests, and for a turn this
 * session already revealed (see `paceStore`).
 */

"use client";

import { useEffect, useState } from "react";

import { selectPaceDone, usePaceStore } from "../state/paceStore";

/** How long the dots show before the lines start landing. */
const TYPING_LEAD_MS = 420;
/** How the lines of a turn land: the gap between them and how long each takes. */
export const LINE_CHOREOGRAPHY = {
  staggerSeconds: 0.26,
  durationSeconds: 0.34,
};
/** Breathing room after the last line before the reply appears. */
const SETTLE_MS = 120;

export type TypingPhase = "typing" | "landing" | "done";

export function useTypedLines(
  /** Null while GAIA is still working out what to say: the dots stay. */
  lineCount: number | null,
  revealKey: string,
  /** Pacing is off (reduced motion), or the turn is history: just record it as seen. */
  isInstant: boolean,
  /** How many times slower than real; for looking at the motion in development. */
  slowness = 1,
): TypingPhase {
  const alreadyDone = usePaceStore(selectPaceDone(revealKey));
  const markDone = usePaceStore((s) => s.markDone);
  const isWaiting = lineCount === null;
  const instant = !isWaiting && (isInstant || alreadyDone);
  const [phase, setPhase] = useState<TypingPhase>(instant ? "done" : "typing");

  useEffect(() => {
    if (lineCount === null) return;
    // Also when a new run forgot a turn that is still on the screen.
    if (instant || phase === "done") {
      if (!alreadyDone) markDone(revealKey);
      return;
    }
    if (phase === "typing") {
      const timer = setTimeout(
        () => setPhase("landing"),
        TYPING_LEAD_MS * slowness,
      );
      return () => clearTimeout(timer);
    }
    const lastLineLandsMs =
      ((lineCount - 1) * LINE_CHOREOGRAPHY.staggerSeconds +
        LINE_CHOREOGRAPHY.durationSeconds) *
      1000;
    const timer = setTimeout(
      () => {
        setPhase("done");
        markDone(revealKey);
      },
      (lastLineLandsMs + SETTLE_MS) * slowness,
    );
    return () => clearTimeout(timer);
  }, [phase, instant, alreadyDone, markDone, revealKey, lineCount, slowness]);

  if (isWaiting) return "typing";
  return instant ? "done" : phase;
}
