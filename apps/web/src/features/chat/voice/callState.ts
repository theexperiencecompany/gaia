/** Where a call is. Every part of the screen reads this one answer. */
export type CallPhase =
  | "off"
  | "connecting"
  | "waiting"
  | "you"
  | "working"
  | "gaia";

/** A stretch of speech as it is recognised; its text grows until it is over. */
export interface SpokenSegment {
  id: string;
  text: string;
}

export interface SentMessage {
  id: string;
  text: string;
}

const lettersOf = (text: string) =>
  text.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");

export interface Turns {
  /** What you have said that is not a message in the chat yet. */
  heard: string;
  /** The newest message that came from your voice. */
  sent: SentMessage | null;
}

/**
 * Match what was spoken in a call with the messages sent during it, both oldest first. Words are yours to
 * see in the message box right until the chat shows them, so they are never in both places, and never in none.
 */
export function turnsOf(
  segments: readonly SpokenSegment[],
  messages: readonly SentMessage[],
): Turns {
  let at = 0;
  let sent: SentMessage | null = null;
  for (const message of messages) {
    let rest = lettersOf(message.text);
    const from = at;
    while (at < segments.length) {
      const said = lettersOf(segments[at].text);
      if (!said || !rest.startsWith(said)) break;
      rest = rest.slice(said.length);
      at += 1;
    }
    if (at > from) sent = message;
  }
  const heard = segments
    .slice(at)
    .map(({ text }) => text.trim())
    .filter(Boolean)
    .join(" ");
  return { heard, sent };
}

export interface CallSigns {
  /** The microphone is open: what you say is kept even before GAIA is there to hear it. */
  canHear: boolean;
  heard: string;
  /** You talked GAIA silent, and your first word is still being recognised. */
  isCuttingIn: boolean;
  isGaiaTalking: boolean;
  /** The chat shows that GAIA is at work on something. */
  isAtWork: boolean;
  /** You have been heard, and no answer has been spoken yet. */
  isAnswerDue: boolean;
}

/** Your voice comes before everything: talking over GAIA is your turn at once. */
export function phaseOf({
  canHear,
  heard,
  isCuttingIn,
  isGaiaTalking,
  isAtWork,
  isAnswerDue,
}: CallSigns): Exclude<CallPhase, "off"> {
  if (!canHear) return "connecting";
  if (heard || isCuttingIn) return "you";
  if (isGaiaTalking) return "gaia";
  if (isAtWork || isAnswerDue) return "working";
  return "waiting";
}
