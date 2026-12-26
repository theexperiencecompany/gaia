/** Which way is down, as the phone feels it, in the screen's own axes. */
export interface Gravity {
  x: number;
  y: number;
  z: number;
}

/** How far the phone is tipped from how it was held, each way from -1 to 1. */
export interface Tilt {
  x: number;
  y: number;
}

const G = 9.81;
/** Tipped this far, the light has gone as far as it goes. */
const FULL_TILT = 0.45;

const within = (v: number) => {
  "worklet";
  return Math.max(-1, Math.min(1, v));
};

/** The tilt from one way of holding it to another; none until the phone has felt anything. */
export function tiltBetween(held: Gravity, now: Gravity): Tilt {
  "worklet";
  const sideways = Math.asin(within(now.x / G)) - Math.asin(within(held.x / G));
  const turned = Math.atan2(now.y, now.z) - Math.atan2(held.y, held.z);
  // The short way round, for a phone held near where the angle starts over.
  const forward = Math.atan2(Math.sin(turned), Math.cos(turned));
  return { x: within(sideways / FULL_TILT), y: within(forward / FULL_TILT) };
}

export const isFelt = ({ x, y, z }: Gravity): boolean => {
  "worklet";
  return x !== 0 || y !== 0 || z !== 0;
};
