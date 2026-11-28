/**
 * Emoji-only bubble detection, copied from
 * apps/web/src/features/chat/utils/emojiUtils.ts. A message of one to three
 * emoji renders larger and without the bubble background; the port keeps that
 * behaviour so one-emoji replies match the React transcript.
 */

export const isOnlyEmojis = (text: string | null | undefined): boolean => {
  if (!text) return false;
  const trimmed = text.trim();
  if (!trimmed) return false;

  const emojiRegex =
    /^(?:\p{Extended_Pictographic}|\p{Emoji_Presentation}|\p{Emoji_Modifier_Base}|\p{Emoji_Modifier}|\u200d|\ufe0f|\u20e3|\s)+$/u;

  return (
    emojiRegex.test(trimmed) &&
    !/^[0-9\s]+$/.test(trimmed) &&
    !/^[!@#$%^&*()_+\-=[\]{};':"\\|,.<>/?\s]+$/.test(trimmed)
  );
};

const graphemeSegmenter =
  typeof Intl !== "undefined" && "Segmenter" in Intl
    ? new Intl.Segmenter("en", { granularity: "grapheme" })
    : null;

export const getEmojiCount = (text: string | null | undefined): number => {
  if (!text) return 0;

  if (!graphemeSegmenter) {
    const emojiRegex =
      /(?:\p{Extended_Pictographic}|\p{Emoji_Presentation}|\p{Emoji_Modifier_Base}|\p{Emoji_Modifier}|\u200d|\ufe0f|\u20e3)+/gu;
    const matches = text.match(emojiRegex);
    return matches ? matches.length : 0;
  }

  const emojiRegex =
    /^(?:\p{Extended_Pictographic}|\p{Emoji_Presentation}|\p{Emoji_Modifier_Base}|\p{Emoji_Modifier}|\u200d|\ufe0f|\u20e3)+$/u;
  let count = 0;
  for (const { segment } of graphemeSegmenter.segment(text)) {
    if (emojiRegex.test(segment)) {
      count++;
    }
  }
  return count;
};
