import type { MascotActivity } from "@gaia/shared/mascot/state";
import { useEffect, useState } from "react";

/** GAIA is glad to be here: a small party on the way in, then a smile. */
const ARRIVING: readonly (MascotActivity & { ms: number })[] = [
  { state: "celebrating", ms: 1500 },
  { state: "idle", mood: "happy", ms: 1200 },
];

/** What GAIA does as it comes over from onboarding; nothing after that, or for a chat opened any other way. */
export function useArrival(isArriving: boolean): MascotActivity | undefined {
  const [nth, setNth] = useState(isArriving ? 0 : ARRIVING.length);
  const act = ARRIVING.at(nth);
  useEffect(() => {
    if (!act) return;
    const timer = setTimeout(() => setNth((now) => now + 1), act.ms);
    return () => clearTimeout(timer);
  }, [act]);
  return act;
}
