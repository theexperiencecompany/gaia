import { getEmojiCount, isOnlyEmojis } from "@gaia/shared/utils";

/** Web's sizes for a message of one, two or three emoji and nothing else. */
const SIZES = [64, 48, 36];

/** The size an emoji-only message is drawn at, null for any other message. */
export function bigEmojiSize(text: string): number | null {
  if (!isOnlyEmojis(text)) return null;
  return SIZES[getEmojiCount(text) - 1] ?? null;
}
