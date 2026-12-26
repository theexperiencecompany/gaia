import { useReducedMotion } from "motion/react";
import { type RefObject, useEffect, useState } from "react";
import { lookAt } from "@/features/mascot/lib/pointer";

export const FLIGHT_MS = 2600;
/** Nearer than this the pointer scares it off. */
const SCARED_PX = 120;
const EDGE_PX = 70;

const ease = (t: number) => t * t * (3 - 2 * t);

/** Somewhere in the open upper part of the page, away from the pointer. */
function newPerch(away: { x: number; y: number }) {
  let best = { x: 0, y: 0, far: -1 };
  for (let i = 0; i < 6; i++) {
    const x = EDGE_PX + Math.random() * (window.innerWidth - EDGE_PX * 2);
    const y = EDGE_PX + Math.random() * window.innerHeight * 0.3;
    const far = Math.hypot(x - away.x, y - away.y);
    if (far > best.far) best = { x, y, far };
  }
  return best;
}

/** The moth: flies its path out of the box, settles, and flutters off when the pointer comes near. */
export function useMoth(
  mothRef: RefObject<HTMLElement | null>,
  pathRef: RefObject<SVGPathElement | null>,
  flight: number,
): { hasLeft: boolean } {
  const isCalm = useReducedMotion() ?? false;
  const [leftFlight, setLeftFlight] = useState(0);

  useEffect(() => {
    const moth = mothRef.current;
    const path = pathRef.current;
    if (!moth || !path) return;
    const length = path.getTotalLength();
    const onPath = (part: number) => {
      const at = path.getPointAtLength(length * part);
      const toScreen = path.getScreenCTM();
      return toScreen ? at.matrixTransform(toScreen) : at;
    };
    const put = (x: number, y: number, turn: number, wings: number) => {
      moth.style.opacity = "1";
      moth.style.transform = `translate(${x}px, ${y}px) translate(-50%, -50%) rotate(${turn}deg) scaleX(${wings})`;
    };
    if (isCalm) {
      const end = onPath(1);
      put(end.x, end.y, 34, 1);
      return;
    }

    let frame = 0;
    let last = 0;
    let begun = 0;
    let wing = 0;
    let turn = 20;
    let perch: { x: number; y: number } | null = null;
    let at = onPath(0);
    const pointer = { x: -9999, y: -9999 };
    const onPointer = (event: PointerEvent) => {
      pointer.x = event.clientX;
      pointer.y = event.clientY;
    };

    const step = (now: number) => {
      begun ||= now;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const part = Math.min(1, (now - begun) / FLIGHT_MS);
      const from = at;
      if (part < 1) {
        at = onPath(ease(part));
        lookAt(at.x, at.y);
      } else {
        if (Math.hypot(pointer.x - at.x, pointer.y - at.y) < SCARED_PX) {
          perch = newPerch(pointer);
          setLeftFlight(flight);
        }
        // Until it is scared off it stays where the path ends, wherever a resize puts that.
        const goal = perch ?? onPath(1);
        const pull = 1 - Math.exp(-(perch ? 2.4 : 9) * dt);
        at = new DOMPoint(
          at.x + (goal.x - at.x) * pull,
          at.y + (goal.y - at.y) * pull,
        );
      }
      const dx = at.x - from.x;
      const dy = at.y - from.y;
      const speed = Math.hypot(dx, dy) / Math.max(dt, 0.001);
      const isMoving = speed > 25;
      wing += dt * (isMoving ? 34 : 3.2);
      const heading = isMoving
        ? Math.max(
            -70,
            Math.min(70, (dx / Math.max(1, Math.abs(dy) + Math.abs(dx))) * 70),
          )
        : 28;
      turn += (heading - turn) * (1 - Math.exp(-6 * dt));
      const flutter = isMoving
        ? Math.sin(now / 70) * 5
        : Math.sin(now / 900) * 2.5;
      const open = isMoving ? 0.62 : 0.86;
      put(at.x, at.y + flutter, turn, open + (1 - open) * Math.sin(wing));
      frame = requestAnimationFrame(step);
    };
    window.addEventListener("pointermove", onPointer, { passive: true });
    frame = requestAnimationFrame(step);
    return () => {
      window.removeEventListener("pointermove", onPointer);
      cancelAnimationFrame(frame);
    };
  }, [mothRef, pathRef, flight, isCalm]);

  return { hasLeft: leftFlight === flight };
}
