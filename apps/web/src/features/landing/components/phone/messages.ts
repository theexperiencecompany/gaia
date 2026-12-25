import type {
  MessageRun,
  TimedMessage,
} from "@/features/landing/components/phone/messages.types";

export const CONTACT = "GAIA";
export const CONTACT_PHOTO = "/images/landing/gaia-avatar.webp";
export const CLOCK = "9:41";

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
