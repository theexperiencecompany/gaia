import { useReducedMotion } from "motion/react";
import { type RefObject, useLayoutEffect, useRef, useState } from "react";

const GROW = { duration: 380, easing: "cubic-bezier(0.32, 0.72, 0, 1)" };
/** The answer takes the bubble over in the same moment, or it is another one. */
const SAME_MOMENT_MS = 400;

let left: { width: number; at: number } | null = null;

const justLeft = () =>
  left && performance.now() - left.at < SAME_MOMENT_MS ? left : null;

/** The bubble GAIA says its work in; as it goes, the answer can take it over. */
export function useStatusBubble(): RefObject<HTMLDivElement | null> {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const bubble = ref.current;
    left = null;
    return () => {
      if (bubble)
        left = {
          width: bubble.getBoundingClientRect().width,
          at: performance.now(),
        };
    };
  }, []);
  return ref;
}

/** The answer's first bubble: it starts as wide as the status it replaces, and settles to its own words. */
export function useGrownBubble(isFirstOfNewest: boolean): {
  ref: RefObject<HTMLDivElement | null>;
  isGrown: boolean;
} {
  const ref = useRef<HTMLDivElement>(null);
  const isCalm = useReducedMotion() ?? false;
  const [isGrown] = useState(() => isFirstOfNewest && left !== null);
  useLayoutEffect(() => {
    const from = justLeft();
    if (!isGrown || !from || isCalm) return;
    left = null;
    ref.current?.animate({ minWidth: [`${from.width}px`, "0px"] }, GROW);
  }, [isGrown, isCalm]);
  return { ref, isGrown };
}
