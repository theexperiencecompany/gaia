import { Text } from "react-native";
import { MarkdownRenderer } from "@/components/ui/markdown-renderer";
import { isPlainText } from "@/components/ui/plain-text";
import { bigEmojiSize } from "./big-emoji";
import { MessageBubble } from "./MessageBubble";

interface AiBubbleProps {
  text: string;
  isStreaming: boolean;
  hasTail: boolean;
  onHold?: () => void;
}

/** One bubble of a reply; an emoji on its own is drawn large, without one. */
export function AiBubble({
  text,
  isStreaming,
  hasTail,
  onHold,
}: AiBubbleProps) {
  const emojiSize = bigEmojiSize(text);
  if (emojiSize)
    return (
      <Text style={{ fontSize: emojiSize, lineHeight: emojiSize + 8 }}>
        {text}
      </Text>
    );
  return (
    <MessageBubble
      hasTail={hasTail}
      isWide={!isPlainText(text)}
      onHold={onHold}
    >
      <MarkdownRenderer content={text} isStreaming={isStreaming} />
    </MessageBubble>
  );
}
