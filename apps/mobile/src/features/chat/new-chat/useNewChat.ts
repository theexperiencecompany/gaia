import type { MascotActivity } from "@gaia/shared/mascot/state";
import { useEffect, useState } from "react";
import { Keyboard } from "react-native";
import type { Gaze } from "@/features/mascot/components/MascotCanvas";
import type { FirstStep } from "./first-steps";
import type { Opening } from "./moments";
import type { Suggestion } from "./suggestion-deck";
import { useWriting } from "./useWriting";

/** What a new chat shows, whether it is the person's own or made up. */
export interface NewChatContent {
  opening: Opening;
  /** All there are, the first three to open on. */
  suggestions: readonly Suggestion[];
  /** Absent once every step is done, or while they are not known. */
  steps: readonly FirstStep[] | null;
  onStep: (key: FirstStep["key"]) => void;
}

const PARTY_MS = 3600;
const LOOKS_UP: Gaze = { x: 0, y: -0.7 };

/** A party ends in a smile; everything else goes on for as long as the moment does. */
function useSettling(activity: MascotActivity): MascotActivity {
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
  return isOver ? { state: "idle", mood: "happy" } : activity;
}

function useIsKeyboardUp(): boolean {
  const [isUp, setIsUp] = useState(false);
  useEffect(() => {
    const listeners = [
      Keyboard.addListener("keyboardWillShow", () => setIsUp(true)),
      Keyboard.addListener("keyboardWillHide", () => setIsUp(false)),
    ];
    return () => {
      for (const listener of listeners) listener.remove();
    };
  }, []);
  return isUp;
}

/** The new chat as it is right now, and what GAIA does in it. */
export function useNewChat(
  { opening, onStep, ...content }: NewChatContent,
  draft: string,
  /** In front, with nothing over it. */
  isInFront: boolean,
) {
  const [wantsSteps, setWantsSteps] = useState(false);
  const [caretAt, setCaretAt] = useState(0);
  const [caretBeside, setCaretBeside] = useState(0);
  const isKeyboardUp = useIsKeyboardUp();
  const isWriting = isKeyboardUp || draft.length > 0;
  const isStepsOpen = wantsSteps && !isWriting && content.steps !== null;
  const rests = useSettling(opening.activity);
  const writing = useWriting(draft, caretBeside, opening.activity);
  const looksUp: { activity: MascotActivity; gaze: Gaze } = {
    activity: { state: "idle", mood: "curious" },
    gaze: LOOKS_UP,
  };
  return {
    ...content,
    opening,
    isWriting,
    isStepsOpen,
    /** Nobody is writing or looking elsewhere, so a suggestion may change. */
    isQuiet: isInFront && !isWriting && !isStepsOpen,
    toggleSteps: () => setWantsSteps(!wantsSteps),
    onStep: (key: FirstStep["key"]) => {
      setWantsSteps(false);
      onStep(key);
    },
    uptoCaret: draft.slice(0, caretAt),
    onCaretAt: setCaretAt,
    onCaret: setCaretBeside,
    act:
      writing ?? (isStepsOpen ? looksUp : { activity: rests, gaze: undefined }),
  };
}

export type NewChat = ReturnType<typeof useNewChat>;
