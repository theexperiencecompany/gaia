import { createContext, useContext, useEffect, useEffectEvent } from "react";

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

/** Does in a preview what a finger does in real life, where no cue ever comes. */
export function useCue(cue: CueName, handler: CueHandler): void {
  const { listen } = useContext(RehearsalContext);
  const handle = useEffectEvent(handler);
  useEffect(() => listen(cue, (value) => handle(value)), [cue, listen]);
}
