import type { Place } from "./place";

let left: Place | undefined;

/** Remember where GAIA is on a screen that is about to go, so the next one has it come from there. */
export function leaveFrom(place: Place): void {
  left = place;
}

/** Where GAIA was on the screen before, once. */
export function takeLeftPlace(): Place | undefined {
  const place = left;
  left = undefined;
  return place;
}
