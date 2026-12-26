import type { Place } from "./place";

/** Where a GAIA was, and whether what comes next is worth a small party. */
export interface LeftPlace {
  place: Place;
  isCelebrating: boolean;
}

let left: LeftPlace | undefined;

/** Remember where GAIA is on a screen that is about to go, so the next one has it come from there. */
export function leaveFrom(place: Place, isCelebrating = false): void {
  left = { place, isCelebrating };
}

/** Where GAIA was on the screen before, once. */
export function takeLeftPlace(): LeftPlace | undefined {
  const taken = left;
  left = undefined;
  return taken;
}
