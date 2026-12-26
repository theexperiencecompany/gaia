import { useSyncExternalStore } from "react";
import { MAX_SCALE, SHOWN } from "@/features/not-found/config/stage";

function subscribe(onChange: () => void) {
  window.addEventListener("resize", onChange);
  return () => window.removeEventListener("resize", onChange);
}

const read = () =>
  Math.min(
    window.innerWidth / SHOWN.width,
    window.innerHeight / SHOWN.height,
    MAX_SCALE,
  );

/** How many pixels one unit of the board is on this screen. */
export function useStageScale(): number {
  return useSyncExternalStore(subscribe, read, () => 1);
}
