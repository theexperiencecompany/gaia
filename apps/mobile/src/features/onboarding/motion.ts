import { createContext, useContext, useEffect, useEffectEvent } from "react";
import {
  Easing,
  type EntryExitAnimationFunction,
  type LayoutAnimationFunction,
  useReducedMotion,
  withSpring,
  withTiming,
} from "react-native-reanimated";

/** Anything that travels: quick to answer, no bounce, and it keeps its speed when sent elsewhere. */
const TRAVEL = { mass: 1, stiffness: 260, damping: 33 };
/** Anything that appears or goes where it is. */
const FADE_MS = 180;
const FADE = Easing.bezier(0.23, 1, 0.32, 1);
/** How far things rise into their place. */
export const RISE = 10;

/** What a preview can do by itself, as a finger would. */
export type CueName =
  | "pick"
  | "continue"
  | "write"
  | "type"
  | "hideKeyboard"
  | "showKeyboard"
  | "send"
  | "back"
  | "drag"
  | "return";

export type CueHandler = (value: string) => void;

export interface Rehearsal {
  /** How many times slower than real. */
  slowness: number;
  isStill: boolean;
  /** Listens for a cue; answers how to stop. */
  listen: (cue: CueName, handler: CueHandler) => () => void;
}

const REAL_LIFE: Rehearsal = {
  slowness: 1,
  isStill: false,
  listen: () => () => undefined,
};

/** Real life, unless /dev/onboarding is playing one moment. */
export const RehearsalContext = createContext<Rehearsal>(REAL_LIFE);

export interface Motion {
  /** For waits that are not movement, such as GAIA typing. */
  slowness: number;
  isStill: boolean;
  /** For withSpring. */
  travel: typeof TRAVEL | { duration: number };
  /** For withTiming. */
  fade: { duration: number; easing: typeof FADE };
}

/** How everything moves here: one spring, one fade, and nothing at all when motion is reduced. */
export function useMotion(): Motion {
  const rehearsal = useContext(RehearsalContext);
  const prefersStill = useReducedMotion();
  const { slowness } = rehearsal;
  const isStill = rehearsal.isStill || prefersStill;
  return {
    slowness,
    isStill,
    travel: isStill
      ? { duration: 0 }
      : {
          mass: TRAVEL.mass,
          stiffness: TRAVEL.stiffness / slowness ** 2,
          damping: TRAVEL.damping / slowness,
        },
    fade: { duration: isStill ? 0 : FADE_MS * slowness, easing: FADE },
  };
}

type Animation = EntryExitAnimationFunction | undefined;

/** Fades in while it rises into its place. */
export function appears({ isStill, travel, fade }: Motion): Animation {
  if (isStill) return undefined;
  return () => {
    "worklet";
    return {
      initialValues: { opacity: 0, transform: [{ translateY: RISE }] },
      animations: {
        opacity: withTiming(1, fade),
        transform: [{ translateY: withSpring(0, travel) }],
      },
    };
  };
}

/** Fades in where it already is. */
export function fadesIn({ isStill, fade }: Motion): Animation {
  if (isStill) return undefined;
  return () => {
    "worklet";
    return {
      initialValues: { opacity: 0 },
      animations: { opacity: withTiming(1, fade) },
    };
  };
}

export function fadesOut({ isStill, fade }: Motion): Animation {
  if (isStill) return undefined;
  return () => {
    "worklet";
    return {
      initialValues: { opacity: 1 },
      animations: { opacity: withTiming(0, fade) },
    };
  };
}

/** Slides between its place and `away` under it. Glass that starts invisible is never drawn. */
export function slides(
  { isStill, travel }: Motion,
  direction: "in" | "out",
  away: number,
): Animation {
  if (isStill) return undefined;
  const from = direction === "in" ? away : 0;
  const to = direction === "in" ? 0 : away;
  return () => {
    "worklet";
    return {
      initialValues: { transform: [{ translateY: from }] },
      animations: { transform: [{ translateY: withSpring(to, travel) }] },
    };
  };
}

/** Moves and grows from the room it had to the room it gets. */
export function reshapes({
  isStill,
  travel,
}: Motion): LayoutAnimationFunction | undefined {
  if (isStill) return undefined;
  return (values) => {
    "worklet";
    return {
      initialValues: {
        originX: values.currentOriginX,
        originY: values.currentOriginY,
        width: values.currentWidth,
        height: values.currentHeight,
      },
      animations: {
        originX: withSpring(values.targetOriginX, travel),
        originY: withSpring(values.targetOriginY, travel),
        width: withSpring(values.targetWidth, travel),
        height: withSpring(values.targetHeight, travel),
      },
    };
  };
}

/** Does in a preview what a finger does in real life, where no cue ever comes. */
export function useCue(cue: CueName, handler: CueHandler): void {
  const { listen } = useContext(RehearsalContext);
  const handle = useEffectEvent(handler);
  useEffect(() => listen(cue, (value) => handle(value)), [cue, listen]);
}
