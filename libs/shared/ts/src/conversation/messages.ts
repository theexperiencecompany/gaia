import type { ReplyToMessageData } from "../api/generated";

const QUOTE_LENGTH = 150;

/** A message the user acts on: copies, quotes, pins. */
export interface MessageRef {
  id: string;
  text: string;
  role: ReplyToMessageData["role"];
}

/** A reply's words as they are copied: its bubbles, a blank line apart. */
export const copyText = (bubbles: readonly string[]): string =>
  bubbles.join("\n\n");

/** What a reply quotes of a message: its start. */
export const replyQuote = ({
  id,
  text,
  role,
}: MessageRef): ReplyToMessageData => ({
  id,
  role,
  content:
    text.length > QUOTE_LENGTH ? `${text.slice(0, QUOTE_LENGTH)}...` : text,
});
