import { type RefObject, useCallback, useEffect, useState } from "react";

interface Pace {
  /** How many steps one example takes to finish. */
  steps?: number;
  stepMs?: number;
  /** How long a finished example stays to be read. */
  restMs: number;
  /** A head start for its neighbours, so side by side they never change at once. */
  firstMs?: number;
  /** Nothing changes while this is set, such as with one of them open. */
  isPaused?: boolean;
}

interface ExampleProgress<T> {
  example: T;
  index: number;
  step: number;
  /** On to the next example now. */
  next: () => void;
  /** Spread on the example: it stays put while the pointer is on it. */
  hold: { onPointerEnter: () => void; onPointerLeave: () => void };
}

/** Plays examples one after another while they are on screen: every step of one, a rest, then the next. */
export function useExamples<T>(
  ref: RefObject<HTMLElement | null>,
  examples: readonly T[],
  { steps = 0, stepMs = 0, restMs, firstMs = 0, isPaused = false }: Pace,
): ExampleProgress<T> {
  const [{ turn, step }, setAt] = useState({ turn: 0, step: 0 });
  const [isSeen, setIsSeen] = useState(false);
  const [isHeld, setIsHeld] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      ([entry]) => setIsSeen(entry.isIntersecting),
      { threshold: 0.35 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [ref]);

  useEffect(() => {
    if (!isSeen || isPaused) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setAt((at) => (at.step === steps ? at : { ...at, step: steps }));
      return;
    }
    const isDone = step === steps;
    if (isDone && isHeld) return;
    const timer = setTimeout(
      () =>
        setAt(isDone ? { turn: turn + 1, step: 0 } : { turn, step: step + 1 }),
      (isDone ? restMs : stepMs) + (turn === 0 && step === 0 ? firstMs : 0),
    );
    return () => clearTimeout(timer);
  }, [isSeen, isPaused, isHeld, turn, step, steps, stepMs, restMs, firstMs]);

  const next = useCallback(
    () => setAt((at) => ({ turn: at.turn + 1, step: 0 })),
    [],
  );

  return {
    example: examples[turn % examples.length],
    index: turn % examples.length,
    step,
    next,
    hold: {
      onPointerEnter: () => setIsHeld(true),
      onPointerLeave: () => setIsHeld(false),
    },
  };
}
