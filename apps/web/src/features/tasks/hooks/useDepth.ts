"use client";

import { animate, type MotionValue, useMotionValue } from "motion/react";
import { useEffect } from "react";

const SETTLE = { duration: 0.4, ease: [0.16, 1, 0.3, 1] as const };

/** How far back a card of the stack sits. It comes forward as the one in front is pulled away. */
export function useDepth(place: number, pull: MotionValue<number>) {
  const depth = useMotionValue(place);
  useEffect(() => {
    // The front card's effect runs first, so the pull is spent before the others listen.
    if (place === 0) pull.set(0);
    const settle = animate(depth, place, SETTLE);
    if (place === 0) return () => settle.stop();
    const unfollow = pull.on("change", (amount) => {
      settle.stop();
      depth.set(place - amount);
    });
    return () => {
      settle.stop();
      unfollow();
    };
  }, [place, pull, depth]);
  return depth;
}
