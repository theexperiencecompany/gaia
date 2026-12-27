import { useReducedMotion } from "motion/react";
import { useEffect, useState } from "react";

/** How many of these moments (ms from when it is first shown) have passed; all of them at once for whoever wants no motion. */
export function useBeats(moments: readonly number[]): number {
  const isStill = useReducedMotion() ?? false;
  const [passed, setPassed] = useState(0);
  useEffect(() => {
    const timers = moments.map((at, index) =>
      setTimeout(() => setPassed(index + 1), at),
    );
    return () => timers.forEach(clearTimeout);
  }, [moments]);
  return isStill ? moments.length : passed;
}
