/** GAIA's side of a turn, paced: the whole turn lands as one staggered motion (see `useTypedLines`). */

"use client";

import { LINE_CHOREOGRAPHY, useTypedLines } from "../hooks/useTypedLines";
import { OnboardingBotBubble } from "./OnboardingBotBubble";

interface OnboardingPacedBubblesProps {
  lines: string[];
  /** Stable id for this turn; a turn already revealed this session is instant. */
  revealKey: string;
  /** An answered turn from the transcript: render at once, never pace. */
  instant?: boolean;
}

export function OnboardingPacedBubbles({
  lines,
  revealKey,
  instant = false,
}: OnboardingPacedBubblesProps) {
  const hasLanded = useTypedLines(lines.length, revealKey, instant);
  return (
    <OnboardingBotBubble
      lines={lines}
      partChoreography={hasLanded ? undefined : LINE_CHOREOGRAPHY}
    />
  );
}
