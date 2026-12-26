import type { MascotActivity } from "@shared/mascot/state";
import { useMemo } from "react";
import type { StoryProgress } from "@/features/landing/components/home/chat/useStories";

const ASKING: MascotActivity = { state: "needsYou" };
const DONE: MascotActivity = { state: "done" };

/** What GAIA acts out at this point of a story. */
export function useActing({ work, has }: StoryProgress): MascotActivity {
  const isDone = has("done");
  const isAsking = has("offered") && !has("doing");
  return useMemo(() => {
    if (isDone) return DONE;
    return isAsking ? ASKING : work;
  }, [isDone, isAsking, work]);
}
