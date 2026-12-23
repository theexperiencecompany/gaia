import { useEffect, useEffectEvent } from "react";

const STEPS: Readonly<Record<string, number>> = {
  ArrowLeft: -1,
  ArrowRight: 1,
};

/** Left and right arrow keys as steps of -1 and 1. */
export function useArrowKeys(
  isEnabled: boolean,
  onStep: (step: number) => void,
) {
  const step = useEffectEvent(onStep);
  useEffect(() => {
    if (!isEnabled) return;
    const onKey = ({ key }: KeyboardEvent) => {
      if (key in STEPS) step(STEPS[key]);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [isEnabled]);
}
