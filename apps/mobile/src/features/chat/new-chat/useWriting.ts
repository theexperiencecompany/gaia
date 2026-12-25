import type { MascotActivity } from "@gaia/shared/mascot/state";
import { useEffect, useState } from "react";
import type { Gaze } from "@/features/mascot/components/MascotCanvas";
import type { Act } from "@/features/mascot/lib/actor";

/** GAIA perks up at the first letter, a little longer when it was asleep. */
const PERKS_MS = 520;
const WAKES_MS = 750;
/** No letter for this long is a pause: GAIA looks up at the person. */
const PAUSE_MS = 1500;

const FRONT: Gaze = { x: 0, y: 0 };
/** The message box is well below GAIA. */
const DOWN = 0.9;
/** How far beside GAIA the caret is when it looks as far aside as it can. */
const FULL_LOOK = 150;

type Phase = "perks" | "reads" | "waits";

/** What GAIA does while someone writes to it on a new chat; undefined while the box is empty. */
export function useWriting(
  draft: string,
  /** The caret, in points beside GAIA's middle. */
  caretBeside: number,
  before: MascotActivity,
): Act | undefined {
  const isWriting = draft.trim().length > 0;
  const [phase, setPhase] = useState<Phase>("perks");
  const [wasAsleep, setWasAsleep] = useState(false);

  useEffect(() => {
    if (!isWriting) return;
    const isAsleep = before.state === "asleep";
    setWasAsleep(isAsleep);
    setPhase("perks");
    const timer = setTimeout(
      () => setPhase("reads"),
      isAsleep ? WAKES_MS : PERKS_MS,
    );
    return () => clearTimeout(timer);
  }, [isWriting, before.state]);

  useEffect(() => {
    if (!draft) return;
    setPhase((now) => (now === "waits" ? "reads" : now));
    const timer = setTimeout(() => setPhase("waits"), PAUSE_MS);
    return () => clearTimeout(timer);
  }, [draft]);

  if (!isWriting) return undefined;
  const looks = (mood: string | undefined, gaze: Gaze): Act => ({
    activity: { state: "idle", mood },
    gaze,
  });
  if (phase === "perks")
    return looks(wasAsleep ? "surprised" : "excited", FRONT);
  if (phase === "waits") return looks("hopeful", FRONT);
  const aside = Math.max(-1, Math.min(1, caretBeside / FULL_LOOK));
  return looks(undefined, { x: aside, y: DOWN });
}
