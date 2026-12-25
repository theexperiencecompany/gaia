import { isStepRunning } from "@gaia/shared/cards/thread/live-steps";
import {
  type ConversationView,
  DISPLAY_STATE,
  DISPLAY_STATUS_TEXT,
  type LoadingRow,
} from "@gaia/shared/conversation";
import { getRandomThinkingMessage } from "@gaia/shared/utils";
import { useEffect, useState } from "react";
import { usePhoneNotificationsStore } from "@/features/notifications/phone-notifications";
import type { WorkingLine } from "./WorkingRow";

const SLOW_MS = 8000;
const SLOW_NOTE = "This one takes a bit. You can close the app, I'll buzz you.";

/** Whether the answer is on its way in: GAIA has started to write, and no tool runs beside it. */
export function isAnswering({ drafts }: ConversationView): boolean {
  const draft = drafts.at(-1);
  if (!draft) return false;
  const { bubbles, timeline } = draft.content;
  return bubbles.some((bubble) => bubble.trim()) && !isStepRunning(timeline);
}

/** The words beside GAIA while it works; nothing once the answer itself is there to read. */
export function useWorkingLine(
  view: ConversationView,
  { visible, status, progress }: LoadingRow,
): WorkingLine | null {
  // One playful line per thinking phase, not a new one per frame.
  const isThinking = status === DISPLAY_STATE.THINKING;
  const [thought, setThought] = useState(getRandomThinkingMessage);
  useEffect(() => {
    if (isThinking) setThought(getRandomThinkingMessage());
  }, [isThinking]);

  const [isSlow, setIsSlow] = useState(false);
  useEffect(() => {
    if (!visible) return;
    const timer = setTimeout(() => setIsSlow(true), SLOW_MS);
    return () => {
      clearTimeout(timer);
      setIsSlow(false);
    };
  }, [visible]);
  // It only promises to buzz a phone it can.
  const canBuzz = usePhoneNotificationsStore(
    ({ permission, isOff }) => permission === "granted" && !isOff,
  );

  if (!visible || isAnswering(view)) return null;
  return {
    text:
      progress?.message ?? (isThinking ? thought : DISPLAY_STATUS_TEXT[status]),
    detail: progress?.show_category ? progress.integration_name : null,
    note: isSlow && canBuzz ? SLOW_NOTE : null,
  };
}
