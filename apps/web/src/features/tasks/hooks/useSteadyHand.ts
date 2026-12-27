"use client";

import { useRef } from "react";

/** A second press meant for the last ask lands within this; reading the new one takes longer. */
const TOO_SOON_MS = 800;

/** Keeps a second press on one ask from answering the next, which stands in its place the moment the first is answered. */
export function useSteadyHand() {
  const cameAt = useRef(Number.NEGATIVE_INFINITY);
  return {
    /** An answer just put another ask in front. */
    nextCame: () => {
      cameAt.current = Date.now();
    },
    isTooSoon: () => Date.now() - cameAt.current < TOO_SOON_MS,
  };
}

export type SteadyHand = ReturnType<typeof useSteadyHand>;
