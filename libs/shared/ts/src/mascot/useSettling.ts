import { useEffect, useState } from "react";
import type { MascotActivity } from "./activity";

const PARTY_MS = 3600;
const SMILING: MascotActivity = { state: "idle", mood: "happy" };

/** A party ends in a smile; everything else goes on for as long as the moment does. */
export function useSettling(activity: MascotActivity): MascotActivity {
  const [isOver, setIsOver] = useState(false);
  const { state } = activity;
  useEffect(() => {
    if (state !== "celebrating") return;
    const timer = setTimeout(() => setIsOver(true), PARTY_MS);
    return () => {
      clearTimeout(timer);
      setIsOver(false);
    };
  }, [state]);
  return isOver ? SMILING : activity;
}
