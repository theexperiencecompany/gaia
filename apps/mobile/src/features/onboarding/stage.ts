import { createContext, useContext } from "react";
import type { Reacts } from "@/features/mascot/hooks/useActing";
import type { Writing } from "./writing";

/** What a step can ask of what stands around it. */
export interface Stage {
  /** GAIA answers what the person did, looking first at where they touched. */
  react: Reacts;
  /** Opens the message box, or tells it what changed. */
  write: (writing: Writing) => void;
  stopWriting: () => void;
  /**
   * Asks for the keyboard. Call it first thing in the tap: iOS holds the main thread while it
   * brings the keyboard up, and whatever started moving before that would freeze.
   */
  bringKeyboard: () => void;
  /** They tapped beside the box: with nothing written that closes it. */
  putKeyboardAway: () => void;
}

export const StageContext = createContext<Stage | null>(null);

export function useStage(): Stage {
  const stage = useContext(StageContext);
  if (!stage) throw new Error("This belongs in OnboardingFlow");
  return stage;
}
