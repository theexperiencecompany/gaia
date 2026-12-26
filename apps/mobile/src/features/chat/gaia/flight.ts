import type { Place } from "@/features/mascot/place";

/** How far GAIA still is from where it belongs, and how fast it is getting there. */
export interface Drift {
  x: number;
  y: number;
  size: number;
  vx: number;
  vy: number;
  vsize: number;
}

export const ARRIVED: Drift = { x: 0, y: 0, size: 0, vx: 0, vy: 0, vsize: 0 };

/** One lively spring: quick to leave, and a hint of overshoot on landing. */
const STIFFNESS = 170;
const DAMPING = 19;
/** A spring counted in longer steps than this blows up, so a dropped frame is counted in several. */
const STEP_S = 1 / 120;
/** After a longer wait than this the app was away, and nothing should race to catch up. */
const LONGEST_S = 0.1;
/** This near, in points, and this slow, in points a second, nobody sees it move. */
const NEAR = 0.1;
const SLOW = 1;

/** The drift a moment later. */
export function settle(drift: Drift, elapsedMs: number): Drift {
  "worklet";
  let left = Math.min(elapsedMs / 1000, LONGEST_S);
  const next = { ...drift };
  while (left > 0) {
    const step = Math.min(left, STEP_S);
    next.vx += (-STIFFNESS * next.x - DAMPING * next.vx) * step;
    next.vy += (-STIFFNESS * next.y - DAMPING * next.vy) * step;
    next.vsize += (-STIFFNESS * next.size - DAMPING * next.vsize) * step;
    next.x += next.vx * step;
    next.y += next.vy * step;
    next.size += next.vsize * step;
    left -= step;
  }
  const isStill =
    Math.max(Math.abs(next.x), Math.abs(next.y), Math.abs(next.size)) < NEAR &&
    Math.max(Math.abs(next.vx), Math.abs(next.vy), Math.abs(next.vsize)) < SLOW;
  return isStill ? { x: 0, y: 0, size: 0, vx: 0, vy: 0, vsize: 0 } : next;
}

/** The drift that keeps GAIA where it is on screen when the place it belongs moves from one to another. */
export function setOff(drift: Drift, from: Place, to: Place): Drift {
  "worklet";
  return {
    ...drift,
    x: drift.x + from.x - to.x,
    y: drift.y + from.y - to.y,
    size: drift.size + from.size - to.size,
  };
}

/** Further than this in one frame is a jump of what holds it, not scrolling: GAIA follows it softly. */
const JUMP = 40;

export function hasJumped(from: Place, to: Place): boolean {
  "worklet";
  return Math.abs(from.x - to.x) > JUMP || Math.abs(from.y - to.y) > JUMP;
}
