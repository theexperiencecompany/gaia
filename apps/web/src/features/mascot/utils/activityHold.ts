import type {
  MascotActivity,
  MascotState,
} from "@/features/mascot/utils/mascotState";

/** Tools can start and finish in milliseconds; each act stays at least this long, so it can be read. */
const HOLD_MS = 1200;
/** How long GAIA shows how its turn ended before it settles. */
const ENDING_MS: Partial<Record<MascotState, number>> = {
  done: 3500,
  stuck: 6000,
};
/** These never wait for the act before them. */
const AT_ONCE: ReadonlySet<MascotState> = new Set([
  "idle",
  "done",
  "stuck",
  "needsYou",
]);

export interface ActivityHold {
  set: (activity: MascotActivity) => void;
  stop: () => void;
}

/**
 * Turns the stream of activity into calm changes: an act is held for a moment,
 * and only the newest one waiting is shown next. An ending settles into idle.
 */
export function createActivityHold(
  show: (activity: MascotActivity) => void,
): ActivityHold {
  let shown: MascotState = "idle";
  let shownAt = Number.NEGATIVE_INFINITY;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const go = (activity: MascotActivity) => {
    clearTimeout(timer);
    if (activity.state !== shown) shownAt = Date.now();
    shown = activity.state;
    show(activity);
    const settlesIn = ENDING_MS[shown];
    if (settlesIn) timer = setTimeout(() => go({ state: "idle" }), settlesIn);
  };

  return {
    set: (activity) => {
      const wait = HOLD_MS - (Date.now() - shownAt);
      if (
        activity.state === shown ||
        shown === "idle" ||
        AT_ONCE.has(activity.state) ||
        wait <= 0
      ) {
        go(activity);
        return;
      }
      clearTimeout(timer);
      timer = setTimeout(() => go(activity), wait);
    },
    stop: () => clearTimeout(timer),
  };
}
