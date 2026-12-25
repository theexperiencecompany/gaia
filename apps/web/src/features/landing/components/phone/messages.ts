import type { BotPlatform } from "@shared/constants/platforms";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";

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

export const CONTACT = "GAIA";
export const CONTACT_PHOTO = "/images/landing/gaia-avatar.webp";
export const CLOCK = "9:41";

export interface MessageRun {
  id: string;
  from: PhoneMessage["from"];
  items: TimedMessage[];
}

/** Messages in a row from one side, as every chat app stacks them. */
export function toRuns(messages: readonly TimedMessage[]): MessageRun[] {
  const runs: MessageRun[] = [];
  for (const message of messages) {
    const last = runs.at(-1);
    if (last?.from === message.from) last.items.push(message);
    else runs.push({ id: message.id, from: message.from, items: [message] });
  }
  return runs;
}

/** What a sent message's ticks say, from its age and whether it has been answered. */
export function receiptOf(
  message: TimedMessage,
  messages: readonly TimedMessage[],
): "sent" | "delivered" | "read" {
  if (message.enterFrames < 18) return "sent";
  const isAnswered = messages
    .slice(messages.indexOf(message) + 1)
    .some(({ from }) => from === "them");
  return isAnswered ? "read" : "delivered";
}
