"use client";

import type { Act } from "@shared/mascot/activity";
import {
  createContext,
  type RefObject,
  useContext,
  useLayoutEffect,
  useRef,
} from "react";
import { MascotStill } from "@/features/mascot/components/MascotStill";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { cn } from "@/lib/utils";

/** Every place GAIA can be in the chat, with how wide its ball is there. */
export const SLOT_SIZES = { work: 46, hero: 112, reply: 46 } as const;

export type SlotName = keyof typeof SLOT_SIZES;

/** What GAIA does in a place, and where it looks; left out, it follows the pointer. */
export type SlotAct = Pick<Act, "activity"> & Partial<Pick<Act, "gaze">>;

export interface Slot {
  name: SlotName;
  element: HTMLElement;
  /** What it does here instead of what the conversation has it do. */
  act: SlotAct | undefined;
}

/** The first of these that is on screen is where GAIA goes; of two alike, the newest. */
const FIRST_TO_LAST = Object.keys(SLOT_SIZES) as SlotName[];

export const chosenSlot = (slots: readonly Slot[]): Slot | undefined =>
  FIRST_TO_LAST.flatMap((name) =>
    slots.filter((slot) => slot.name === name).slice(-1),
  )[0];

export interface Slots {
  open: (slot: Slot) => () => void;
  update: (element: HTMLElement, act: SlotAct | undefined) => void;
}

const SlotsContext = createContext<Slots | null>(null);
export const SlotsProvider = SlotsContext.Provider;

interface GaiaSlotProps {
  name: SlotName;
  /** Keep its identity between renders. */
  act?: SlotAct;
  className?: string;
}

/** Opens the place while it is on screen. */
function useSlot(
  ref: RefObject<HTMLElement | null>,
  name: SlotName,
  act: SlotAct | undefined,
): boolean {
  const slots = useContext(SlotsContext);
  const actRef = useRef(act);
  // Before the first paint, so GAIA is never seen missing between two places.
  useLayoutEffect(() => {
    const element = ref.current;
    if (!slots || !element) return;
    return slots.open({ name, element, act: actRef.current });
  }, [slots, name, ref]);
  useLayoutEffect(() => {
    actRef.current = act;
    if (ref.current) slots?.update(ref.current, act);
  }, [slots, ref, act]);
  return slots !== null;
}

/** Room for GAIA. A chat has one living GAIA, which comes here while this is on screen; anywhere else this is a picture of it. */
export function GaiaSlot({ name, act, className }: Readonly<GaiaSlotProps>) {
  const ref = useRef<HTMLDivElement>(null);
  const isInChat = useSlot(ref, name, act);
  const size = SLOT_SIZES[name];
  return (
    <div
      ref={ref}
      data-testid={`gaia-slot-${name}`}
      className={cn("relative shrink-0", className)}
      style={{ width: size, height: size }}
    >
      {!isInChat && <GaiaPicture size={size} />}
    </div>
  );
}

/** The user's own GAIA standing still, beside what it said earlier. */
export function GaiaPicture({
  size = SLOT_SIZES.reply,
}: Readonly<{ size?: number }>) {
  const look = useMascot();
  return (
    <div className="relative" style={{ width: size, height: size }}>
      <MascotStill look={look} size={size} />
    </div>
  );
}
