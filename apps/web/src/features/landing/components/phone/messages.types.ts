import type { BotPlatform } from "@shared/constants/platforms";
import type { MascotActivity } from "@shared/mascot/state";

export type ChatPlatform = BotPlatform;

export interface PhoneMessage {
  id: string;
  from: "me" | "them";
  text: string;
  /** The dots show instead of the text, which is still to come. */
  isTyping?: boolean;
}

/** A message and how long it has been there, in 60ths of a second. */
export interface TimedMessage extends PhoneMessage {
  enterFrames: number;
  /** Since its dots turned into text; missing when it never showed any. */
  revealFrames?: number;
}

export interface ChatScreenProps {
  messages: readonly TimedMessage[];
  /** Runs while anything on the screen moves, in 60ths of a second. */
  frame: number;
  /** What GAIA acts out in the photo at the top. */
  activity: MascotActivity;
}

export interface MessageRun {
  id: string;
  from: PhoneMessage["from"];
  items: TimedMessage[];
}
