import type { MascotActivity, MascotState } from "@gaia/shared/mascot/state";
import type { Gaze } from "../components/MascotCanvas";

/** What GAIA is doing on screen, and where it looks. */
export interface Act {
  activity: MascotActivity;
  gaze: Gaze;
}

/** One short thing GAIA does in answer to a person: a face, or an act with its prop. */
export interface MascotReaction {
  mood?: string;
  state?: MascotState;
  date?: MascotActivity["date"];
  ms: number;
}

const FRONT: Gaze = { x: 0, y: 0 };
const IDLE: MascotActivity = { state: "idle" };

/**
 * Plays GAIA's part on a screen: it rests in one act, and answers each thing the person does
 * with a reaction that the next one cuts short. Nothing ever waits for it.
 */
export interface Actor {
  /** What it does when nothing is happening; a reaction under way is finished first. */
  settleInto: (activity: MascotActivity) => void;
  /** One reaction, or a few in a row, then back to rest. */
  react: (...reactions: readonly MascotReaction[]) => void;
  /** Look somewhere until the reaction that follows is over. */
  lookAt: (gaze: Gaze) => void;
  current: () => Act;
  subscribe: (listener: () => void) => () => void;
  stop: () => void;
}

export function createActor(slowness = 1): Actor {
  const listeners = new Set<() => void>();
  let resting = IDLE;
  let act: Act = { activity: IDLE, gaze: FRONT };
  let timer: ReturnType<typeof setTimeout> | undefined;
  let isReacting = false;

  const show = (next: Partial<Act>) => {
    act = { ...act, ...next };
    for (const tell of listeners) tell();
  };
  const settle = () => show({ activity: resting, gaze: FRONT });

  const play = ([now, ...later]: readonly MascotReaction[]) => {
    clearTimeout(timer);
    isReacting = now !== undefined;
    if (!now) {
      settle();
      return;
    }
    const { mood, state = "idle", date } = now;
    show({ activity: { state, mood, date } });
    timer = setTimeout(() => play(later), now.ms * slowness);
  };

  return {
    settleInto: (activity) => {
      resting = activity;
      if (!isReacting) settle();
    },
    react: (...reactions) => play(reactions),
    lookAt: (gaze) => show({ gaze }),
    current: () => act,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    stop: () => clearTimeout(timer),
  };
}
