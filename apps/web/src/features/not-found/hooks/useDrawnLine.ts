import { useReducedMotion } from "motion/react";
import { type RefObject, useEffect } from "react";

/** Draw a line from its start, again each time `run` changes. The path needs pathLength={1} and strokeDasharray={1}. */
export function useDrawnLine(
  lineRef: RefObject<SVGPathElement | null>,
  run: number,
  duration: number,
) {
  const isCalm = useReducedMotion() ?? false;
  // `run` is not read: a new one is what draws the line again.
  useEffect(() => {
    if (isCalm) return;
    const drawing = lineRef.current?.animate(
      [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }],
      { duration, easing: "cubic-bezier(.45,.05,.35,1)", fill: "both" },
    );
    return () => drawing?.cancel();
  }, [lineRef, run, duration, isCalm]);
}
