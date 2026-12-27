import type { Act } from "@shared/mascot/act.types";
import type { SLOT_SIZES } from "./slots";

export type SlotName = keyof typeof SLOT_SIZES;

/** What GAIA does in a place, and where it looks; left out, it follows the pointer. */
export type SlotAct = Pick<Act, "activity"> & Partial<Pick<Act, "gaze">>;

export interface Slot {
  name: SlotName;
  /** How wide its ball is here. */
  size: number;
  element: HTMLElement;
  /** What it does here instead of what the conversation has it do. */
  act: SlotAct | undefined;
}

export interface Slots {
  /** The place GAIA is in now. */
  holder: SlotName | undefined;
  open: (slot: Slot) => () => void;
  update: (element: HTMLElement, act: SlotAct | undefined) => void;
}
