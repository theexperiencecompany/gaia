import { useLayoutEffect } from "react";
import { useStage } from "../stage";
import type { Writing } from "../writing";

/** Opens the message box while this is here. Its words go to `onSend`. */
export function OwnWords({ initial, onSend, onLeave }: Writing) {
  const { write, stopWriting } = useStage();
  useLayoutEffect(
    () => write({ initial, onSend, onLeave }),
    [write, initial, onSend, onLeave],
  );
  useLayoutEffect(() => stopWriting, [stopWriting]);
  return null;
}
