import { createContext, type ReactNode } from "react";
import type { SharedValue } from "react-native-reanimated";
import type { ThreadRowHandle } from "./resting-thread";

export interface Thread {
  addRow: (row: ThreadRowHandle) => () => void;
  offset: SharedValue<number>;
  reveal: SharedValue<number>;
}

export const ThreadContext = createContext<Thread | null>(null);

/** What the message box is open for. */
export interface Writing {
  label: string;
  placeholder: string;
  maxLength: number;
  initial?: string;
  onSend: (words: string) => void;
  /** Closed without sending. */
  onLeave: () => void;
}

export interface FooterPlace {
  /** Floats this until it is hidden; a different id leaves as this one arrives. */
  show: (id: string, content: ReactNode) => void;
  hide: (id: string) => void;
  /** Opens the message box, or tells it what changed. */
  write: (writing: Writing) => void;
  stopWriting: () => void;
  /**
   * Asks for the keyboard. Call it first thing in the tap: iOS holds the main thread while it
   * brings the keyboard up, and whatever started moving before that would freeze.
   */
  bringKeyboard: () => void;
}

export const FooterContext = createContext<FooterPlace | null>(null);
