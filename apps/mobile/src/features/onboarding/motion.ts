import { createContext, useContext } from "react";
import { Easing } from "react-native-reanimated";

/** How things settle here: quick to answer, soft to stop. */
export const SETTLE = Easing.bezier(0.32, 0.72, 0, 1);
export const EASE_OUT = Easing.bezier(0.23, 1, 0.32, 1);

export interface Rehearsal {
  /** How many times slower than real. */
  slowness: number;
  /** An answer that picks itself, for a moment nobody can tap in time. */
  pick?: string;
}

/** Real life, unless /dev/onboarding is showing one moment slowed down. */
export const RehearsalContext = createContext<Rehearsal>({ slowness: 1 });

export const useRehearsal = () => useContext(RehearsalContext);
