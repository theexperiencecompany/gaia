import { animate, useReducedMotion } from "motion/react";
import { useCallback, useLayoutEffect, useRef, useState } from "react";

/** One lively spring, the phone's: quick to leave, and a hint of overshoot on landing. */
const FLIGHT = { type: "spring", stiffness: 170, damping: 19 } as const;

/** Across the page it swings a little: sideways it takes longer than up or down. */
const SWING = {
  x: { type: "spring", stiffness: 120, damping: 19 },
  y: { type: "spring", stiffness: 165, damping: 23 },
  scale: { type: "spring", stiffness: 150, damping: 24 },
} as const;

/** Fly over everything on the page and only then go into the place: on the way, scrolling lists would cut it off. */
function flyOver(host: HTMLElement, place: HTMLElement, from: DOMRect) {
  const to = place.getBoundingClientRect();
  Object.assign(host.style, {
    position: "fixed",
    inset: "auto",
    left: `${to.left}px`,
    top: `${to.top}px`,
    width: `${to.width}px`,
    height: `${to.height}px`,
  });
  document.body.append(host);
  const land = () => {
    host.style.cssText = "";
    place.append(host);
  };
  const flight = animate(
    host,
    {
      x: [from.x - to.x, 0],
      y: [from.y - to.y, 0],
      scale: [from.width / to.width, 1],
    },
    SWING,
  );
  let isOver = false;
  flight.then(() => {
    if (!isOver) land();
  });
  return () => {
    isOver = true;
    flight.stop();
  };
}

/**
 * An element that lives in one place after another and flies between them. It is moved, never
 * made anew, so the canvas inside keeps playing.
 */
export function useMovingHost(
  place: HTMLElement | undefined,
  /** The place is in the message box, outside the list the others scroll in. */
  isOutside = false,
): {
  host: HTMLElement | null;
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
  // In flight it is on the page itself, where nothing else takes it away.
  useLayoutEffect(() => () => host?.remove(), [host]);
  const left = useRef<DOMRect | null>(null);
  const wasOutside = useRef(isOutside);

  const remember = useCallback(() => {
    if (host?.isConnected) left.current = host.getBoundingClientRect();
  }, [host]);

  useLayoutEffect(() => {
    if (!host || !place) return;
    remember();
    const from = left.current;
    const crosses = isOutside || wasOutside.current;
    wasOutside.current = isOutside;
    if (crosses && from?.width && !isCalm) {
      host.style.cssText = "";
      return flyOver(host, place, from);
    }
    host.style.cssText = "";
    place.append(host);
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
    return () => flight.stop();
  }, [host, place, isOutside, isCalm, remember]);

  return { host, remember };
}
