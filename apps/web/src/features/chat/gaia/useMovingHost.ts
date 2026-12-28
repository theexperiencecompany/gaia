import { animate, useReducedMotion } from "motion/react";
import { useCallback, useLayoutEffect, useRef, useState } from "react";

/** One lively spring, the phone's: quick to leave, and a hint of overshoot on landing. */
const FLIGHT = { type: "spring", stiffness: 170, damping: 19 } as const;

/**
 * An element that lives in one place after another and flies between them. It is moved, never
 * made anew, so the canvas inside keeps playing.
 */
export function useMovingHost(place: HTMLElement | undefined): {
  host: HTMLElement | null;
  /** Increments every time host is appended to a new connected slot so observers/canvas refresh. */
  moveCount: number;
  /** Remember where it is now; call it just before its place leaves the page. */
  remember: () => void;
} {
  const isCalm = useReducedMotion() ?? false;
  const [host] = useState(() => {
    if (typeof document === "undefined") return null;
    const element = document.createElement("div");
    element.className = "absolute inset-0 z-20 origin-top-left";
    return element;
  });
  const [moveCount, setMoveCount] = useState(0);
  const left = useRef<DOMRect | null>(null);

  const remember = useCallback(() => {
    if (host?.isConnected) left.current = host.getBoundingClientRect();
  }, [host]);

  useLayoutEffect(() => {
    if (!host || !place?.isConnected) return;
    remember();
    const from = left.current;
    place.append(host);
    host.style.transform = "";
    setMoveCount((n) => n + 1);
    const to = host.getBoundingClientRect();
    if (!from?.width || !to.width || isCalm) return;
    const flight = animate(
      host,
      {
        x: [from.x - to.x, 0],
        y: [from.y - to.y, 0],
        scale: [from.width / to.width, 1],
      },
      FLIGHT,
    );
    return () => {
      flight.stop();
      host.style.transform = "";
    };
  }, [host, place, isCalm, remember]);

  return { host, moveCount, remember };
}
