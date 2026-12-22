import type { Reaction, ReplyToMessageData } from "@gaia/shared/api/generated";
import { SymbolView } from "expo-symbols";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { haptics } from "@/ui/haptics";
import { colors, fonts } from "@/ui/theme";

const EMOJI_ONLY = /^[\u{1F000}-\u{1FFFF}\u{2600}-\u{27BF}\s]+$/u;

function emojiFontSize(text: string): number | null {
  const trimmed = text.trim();
  if (!EMOJI_ONLY.test(trimmed)) return null;
  const count = [...trimmed.replace(/\s/g, "")].length;
  if (trimmed.length > 0 && count === 1) return 48;
  if (count === 2) return 38;
  if (count === 3) return 30;
  return null;
}

export interface UserBubbleProps {
  testID?: string;
  text: string;
  pending?: boolean;
  failed?: boolean;
  onRetry?: () => void;
  quote?: ReplyToMessageData | null;
  reaction?: Reaction | null;
  at?: string;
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

/** Right-aligned sent bubble: soft surface pill, no avatar, emoji-only gets large glyphs. */
export function UserBubble({
  testID,
  text,
  pending = false,
  failed = false,
  onRetry,
  quote,
  reaction,
  at,
}: UserBubbleProps) {
  const bigEmoji = emojiFontSize(text);
  return (
    <View style={[styles.row, pending && { opacity: 0.92 }]} testID={testID}>
      <View style={styles.column}>
        {quote ? (
          <View style={styles.quote}>
            <Text style={styles.quoteLabel}>
              {quote.role === "user" ? "You" : "Gaia"}
            </Text>
            <Text style={styles.quoteText} numberOfLines={2}>
              {quote.content}
            </Text>
          </View>
        ) : null}

        {bigEmoji ? (
          <Text style={{ fontSize: bigEmoji, lineHeight: bigEmoji + 8 }}>
            {text.trim()}
          </Text>
        ) : (
          <View style={styles.bubble}>
            <Text style={styles.text} selectable>
              {text}
            </Text>
          </View>
        )}

        {reaction?.emoji ? (
          <View style={styles.reaction}>
            <Text style={styles.reactionEmoji}>{reaction.emoji}</Text>
          </View>
        ) : null}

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
            <SymbolView
              name="exclamationmark.circle.fill"
              size={13}
              tintColor={colors.danger}
            />
            <Text style={styles.failedText}>Not delivered. Tap to retry.</Text>
          </Pressable>
        ) : null}

        {at && !failed ? (
          <Text style={styles.time}>{timeLabel(at)}</Text>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: {
    paddingHorizontal: 16,
    paddingTop: 4,
    paddingBottom: 2,
    flexDirection: "row",
    justifyContent: "flex-end",
  },
  column: {
    maxWidth: "84%",
    alignItems: "flex-end",
    gap: 4,
  },
  bubble: {
    backgroundColor: colors.userBubble,
    borderColor: colors.userBubbleBorder,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: 22,
    borderBottomRightRadius: 8,
    paddingHorizontal: 15,
    paddingVertical: 10,
  },
  text: {
    color: "#ffffff",
    fontFamily: fonts.regular,
    fontSize: 16,
    lineHeight: 23,
    letterSpacing: -0.05,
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
  reaction: {
    backgroundColor: "rgba(255,255,255,0.09)",
    borderRadius: 12,
    paddingHorizontal: 7,
    paddingVertical: 2,
    marginTop: -2,
  },
  reactionEmoji: { fontSize: 14 },
  failedRow: {
    flexDirection: "row",
    alignItems: "center",
    gap: 5,
    paddingTop: 2,
  },
  failedText: {
    color: colors.danger,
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
});
