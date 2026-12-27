import {
  createContext,
  type RefObject,
  useContext,
  useLayoutEffect,
  useRef,
} from "react";
import type { Slot, SlotAct, SlotName, Slots } from "./slots.types";

/** Every place GAIA can be in the chat, with how wide its ball is there: beside words, as tall as a one-line bubble. */
export const SLOT_SIZES = {
  voice: 72,
  work: 40,
  hero: 132,
  reply: 40,
} as const;

/** The first of these that is on screen is where GAIA goes; of two alike, the newest. */
const FIRST_TO_LAST = Object.keys(SLOT_SIZES) as SlotName[];

export const chosenSlot = (slots: readonly Slot[]): Slot | undefined =>
  FIRST_TO_LAST.flatMap((name) =>
    slots.filter((slot) => slot.name === name).slice(-1),
  )[0];

const SlotsContext = createContext<Slots | null>(null);
export const SlotsProvider = SlotsContext.Provider;

/** Opens a place while it is on screen; false outside a chat, where there is no living GAIA to come. */
export function useSlot(
  ref: RefObject<HTMLElement | null>,
  name: SlotName,
  size: number,
  act: SlotAct | undefined,
): { isInChat: boolean; isElsewhere: boolean } {
  const slots = useContext(SlotsContext);
  const open = slots?.open;
  const update = slots?.update;
  const actRef = useRef(act);
  // Before the first paint, so GAIA is never seen missing between two places.
  useLayoutEffect(() => {
    const element = ref.current;
    if (!open || !element) return;
    return open({ name, size, element, act: actRef.current });
  }, [open, name, size, ref]);
  useLayoutEffect(() => {
    actRef.current = act;
    if (ref.current) update?.(ref.current, act);
  }, [update, ref, act]);
  return {
    isInChat: slots !== null,
    // Beside what it said it leaves a picture; in the middle of a new chat it would be there twice.
    isElsewhere:
      slots?.holder === "voice" && (name === "reply" || name === "work"),
  };
}
