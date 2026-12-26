import type {
  FileData,
  Reaction,
  ReplyToMessageData,
} from "@gaia/shared/api/generated";
import { REACTION_OVERHANG_TOP_PX } from "@gaia/shared/constants/reaction-badge";
import { Pressable, Text, View } from "react-native";
import { AlertCircleIcon } from "@/components/icons";
import { haptics } from "@/ui/haptics";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { bigEmojiSize } from "./big-emoji";
import type { SentTool } from "./chat-rows";
import { MessageBubble } from "./MessageBubble";
import { MessageReaction } from "./MessageReaction";
import { SentFiles } from "./SentFiles";
import { ToolChip } from "./ToolChip";

export interface UserBubbleProps {
  testID?: string;
  text: string;
  files?: readonly FileData[];
  tool?: SentTool | null;
  pending?: boolean;
  failed?: boolean;
  onRetry?: () => void;
  quote?: ReplyToMessageData | null;
  reaction?: Reaction | null;
  at?: string;
  withPrev: boolean;
  withNext: boolean;
  onHold?: () => void;
}

function timeLabel(iso?: string): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
  });
}

/** A message the user sent, with GAIA's reaction on it. */
export function UserBubble({
  testID,
  text,
  files = [],
  tool = null,
  pending = false,
  failed = false,
  onRetry,
  quote,
  reaction,
  at,
  withPrev,
  withNext,
  onHold,
}: UserBubbleProps) {
  const colors = useColors();
  const styles = useStyles();
  const emojiSize = bigEmojiSize(text);
  return (
    <View
      style={[
        styles.row,
        { paddingTop: withPrev ? 3 : 8, paddingBottom: withNext ? 3 : 4 },
        pending && { opacity: 0.92 },
        reaction && styles.reacted,
      ]}
      testID={testID}
    >
      <View style={styles.column}>
        {quote ? (
          <View style={styles.quote}>
            <Text style={styles.quoteLabel}>
              {quote.role === "user" ? "You" : "GAIA"}
            </Text>
            <Text style={styles.quoteText} numberOfLines={2}>
              {quote.content}
            </Text>
          </View>
        ) : null}

        <SentFiles files={files} />
        {tool && (
          <View style={styles.tool}>
            <ToolChip name={tool.name} category={tool.category} />
          </View>
        )}

        <View>
          {!text.trim() ? null : emojiSize ? (
            <Text style={{ fontSize: emojiSize, lineHeight: emojiSize + 8 }}>
              {text.trim()}
            </Text>
          ) : (
            <MessageBubble isMine hasTail={!withNext} onHold={onHold}>
              <Text style={styles.text} selectable>
                {text}
              </Text>
            </MessageBubble>
          )}
          {reaction && <MessageReaction reaction={reaction} />}
        </View>

        {failed ? (
          <Pressable
            testID="send-failed-retry"
            accessibilityRole="button"
            accessibilityLabel="Message not delivered. Retry sending"
            onPress={() => {
              haptics.tap();
              onRetry?.();
            }}
            style={({ pressed }) => [
              styles.failedRow,
              pressed && { opacity: 0.75 },
            ]}
          >
            <AlertCircleIcon size={13} color={colors.danger} />
            <Text style={styles.failedText}>Not delivered. Tap to retry.</Text>
          </Pressable>
        ) : null}

        {at && !failed && !withNext ? (
          <Text style={styles.time}>{timeLabel(at)}</Text>
        ) : null}
      </View>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  tool: { alignSelf: "flex-end", marginVertical: 4 },
  row: {
    paddingHorizontal: 16,
    flexDirection: "row",
    justifyContent: "flex-end",
  },
  column: {
    maxWidth: "100%",
    alignItems: "flex-end",
    gap: 4,
  },
  text: {
    color: colors.onAccent,
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 24,
  },
  quote: {
    borderLeftWidth: 2,
    borderLeftColor: colors.accentBorder,
    paddingLeft: 9,
    paddingVertical: 1,
    marginBottom: 2,
    maxWidth: "100%",
  },
  quoteLabel: {
    color: colors.textMuted,
    fontFamily: fonts.semibold,
    fontSize: 11,
    marginBottom: 1,
  },
  quoteText: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 12.5,
    lineHeight: 17,
  },
  reacted: { paddingTop: REACTION_OVERHANG_TOP_PX + 8 },
  failedRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    paddingTop: 2,
  },
  failedText: {
    color: colors.dangerText,
    fontFamily: fonts.medium,
    fontSize: 12.5,
  },
  time: {
    color: colors.textMuted,
    fontFamily: fonts.regular,
    fontSize: 10.5,
    marginRight: 3,
    marginTop: 1,
  },
}));
