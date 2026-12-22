import type {
  ReplyToMessageData,
  ToolTimeline,
} from "@gaia/shared/api/generated";
import { ToolThread } from "@gaia/shared/cards/thread/ToolThread";
import { parseOpenUISegments } from "@gaia/shared/utils";
import { Image } from "expo-image";
import { SymbolView } from "expo-symbols";
import { Pressable, StyleSheet, Text, View } from "react-native";
import { haptics } from "@/ui/haptics";
import { colors, fonts, radii } from "@/ui/theme";
import { AiBubble } from "./AiBubble";
import { ThinkingRow } from "./ThinkingRow";
import { ToolTimelineCards } from "./ToolTimelineCards";

export interface AiMessageProps {
  testID?: string;
  bubbles: readonly string[];
  timeline: ToolTimeline;
  followUps?: readonly string[];
  streaming?: boolean;
  stopped?: boolean;
  failureLine?: string | null;
  canRetry?: boolean;
  imageUrl?: string | null;
  quote?: ReplyToMessageData | null;
  statusText?: string;
  /** Its place in a run of GAIA's messages: only the last one carries the tail. */
  withPrev: boolean;
  withNext: boolean;
  onHold?: () => void;
  onRetry?: () => void;
  onFollowUp?: (action: string) => void;
}

/**
 * One GAIA reply (or piece of work / notice): tool thread, timeline cards,
 * markdown bubbles, then follow-ups, failure or stopped notes. The server
 * orders cards before the final text, matching web.
 */
export function AiMessage({
  testID,
  bubbles,
  timeline,
  followUps = [],
  streaming = false,
  stopped = false,
  failureLine = null,
  canRetry = false,
  imageUrl = null,
  quote = null,
  statusText,
  withPrev,
  withNext,
  onHold,
  onRetry,
  onFollowUp,
}: AiMessageProps) {
  const visibleBubbles = bubbles.filter((bubble) => bubble.trim().length > 0);
  const hasSteps = timeline.steps.length > 0;
  const hasCards = timeline.cards.length > 0;
  const hasText = visibleBubbles.length > 0;
  const hasImage = Boolean(imageUrl);
  const hasAnything = hasSteps || hasCards || hasText || hasImage;

  return (
    <View
      style={[
        styles.root,
        { paddingTop: withPrev ? 3 : 8, paddingBottom: withNext ? 3 : 8 },
      ]}
      testID={testID}
    >
      {quote?.content ? (
        <View style={styles.quote}>
          <Text style={styles.quoteLabel}>
            {quote.role === "user" ? "You" : "Gaia"}
          </Text>
          <Text style={styles.quoteText} numberOfLines={2}>
            {quote.content}
          </Text>
        </View>
      ) : null}

      {hasSteps ? (
        <View style={styles.tools}>
          <ToolThread timeline={timeline} isStreaming={streaming} />
        </View>
      ) : null}

      {hasCards ? (
        <View style={styles.tools}>
          <ToolTimelineCards cards={timeline.cards} isStreaming={streaming} />
        </View>
      ) : null}

      {hasImage && imageUrl ? (
        <View style={styles.imageWrap}>
          <Image
            source={{ uri: imageUrl }}
            style={styles.image}
            contentFit="cover"
          />
        </View>
      ) : null}

      {visibleBubbles.map((bubble, bubbleIndex) => {
        const segments = parseOpenUISegments(bubble, streaming);
        return segments.map((segment, segmentIndex) => {
          const key = `${bubbleIndex}-${segmentIndex}-${segment.offset}`;
          if (segment.type === "openui") {
            return (
              <View key={key} style={styles.openUi}>
                <SymbolView
                  name="sparkles"
                  size={14}
                  tintColor={colors.accent}
                />
                <Text style={styles.openUiText}>
                  {segment.isComplete
                    ? "Interactive view is available on web."
                    : "Building interactive view…"}
                </Text>
              </View>
            );
          }
          if (!segment.content.trim()) return null;
          return (
            <View key={key} style={styles.bubble}>
              <AiBubble
                text={segment.content.trim()}
                isStreaming={streaming}
                onHold={onHold}
                hasTail={
                  !withNext &&
                  bubbleIndex === visibleBubbles.length - 1 &&
                  segmentIndex === segments.length - 1
                }
              />
            </View>
          );
        });
      })}

      {streaming && statusText ? (
        <View style={hasAnything ? styles.statusAfter : undefined}>
          <ThinkingRow text={statusText} />
        </View>
      ) : null}

      {failureLine ? (
        <View style={styles.failure}>
          <SymbolView
            name="exclamationmark.triangle.fill"
            size={14}
            tintColor={colors.danger}
          />
          <Text style={styles.failureText}>{failureLine}</Text>
          {canRetry && onRetry ? (
            <Pressable
              testID="reply-retry-button"
              accessibilityRole="button"
              accessibilityLabel="Retry response"
              onPress={() => {
                haptics.tap();
                onRetry();
              }}
              style={({ pressed }) => [
                styles.retryButton,
                pressed && { opacity: 0.78 },
              ]}
            >
              <SymbolView
                name="arrow.clockwise"
                size={11}
                tintColor={colors.text}
                weight="semibold"
              />
              <Text style={styles.retryLabel}>Retry</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null}

      {stopped && !failureLine ? (
        <Text style={styles.stoppedNote}>Response stopped</Text>
      ) : null}

      {!streaming && !withNext && followUps.length > 0 ? (
        <View style={styles.followUps}>
          {followUps.map((action, index) => (
            <Pressable
              key={`${index}-${action}`}
              testID={`follow-up-${index}`}
              accessibilityRole="button"
              accessibilityLabel={action}
              onPress={() => {
                haptics.selection();
                onFollowUp?.(action);
              }}
              style={({ pressed }) => [
                styles.followUp,
                pressed && { opacity: 0.78 },
              ]}
            >
              <Text style={styles.followUpText}>{action}</Text>
              <SymbolView
                name="arrow.up.right"
                size={11}
                tintColor={colors.textMuted}
                weight="semibold"
              />
            </Pressable>
          ))}
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { width: "100%", gap: 6 },
  quote: {
    marginHorizontal: 16,
    marginBottom: 6,
    borderLeftWidth: 2,
    borderLeftColor: colors.accentBorder,
    paddingLeft: 9,
  },
  quoteLabel: {
    color: colors.textMuted,
    fontFamily: fonts.semibold,
    fontSize: 11,
  },
  quoteText: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 12.5,
    lineHeight: 17,
  },
  tools: { paddingHorizontal: 16 },
  bubble: { paddingLeft: 16, paddingRight: 40 },
  imageWrap: {
    paddingHorizontal: 16,
    paddingVertical: 6,
    alignItems: "flex-start",
  },
  image: {
    width: 240,
    height: 240,
    borderRadius: radii.lg,
    backgroundColor: "rgba(255,255,255,0.05)",
  },
  openUi: {
    flexDirection: "row",
    alignItems: "center",
    gap: 8,
    marginHorizontal: 16,
    marginVertical: 6,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: radii.md,
    backgroundColor: "rgba(255,255,255,0.05)",
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.hairline,
  },
  openUiText: {
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13,
  },
  statusAfter: {
    marginTop: -6,
  },
  failure: {
    flexDirection: "row",
    alignItems: "center",
    flexWrap: "wrap",
    gap: 7,
    paddingHorizontal: 16,
    paddingVertical: 6,
  },
  failureText: {
    flexShrink: 1,
    color: colors.textSecondary,
    fontFamily: fonts.regular,
    fontSize: 13.5,
    lineHeight: 19,
  },
  retryButton: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: radii.pill,
    backgroundColor: "rgba(255,255,255,0.10)",
  },
  retryLabel: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 12.5,
  },
  stoppedNote: {
    paddingHorizontal: 16,
    paddingVertical: 4,
    color: colors.textMuted,
    fontFamily: fonts.medium,
    fontSize: 12.5,
  },
  followUps: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
    paddingHorizontal: 16,
    paddingTop: 8,
    paddingBottom: 2,
  },
  followUp: {
    flexDirection: "row",
    alignItems: "center",
    gap: 6,
    paddingHorizontal: 13,
    paddingVertical: 8,
    borderRadius: radii.pill,
    backgroundColor: "rgba(255,255,255,0.07)",
    borderWidth: StyleSheet.hairlineWidth,
    borderColor: colors.hairline,
  },
  followUpText: {
    color: colors.text,
    fontFamily: fonts.medium,
    fontSize: 13.5,
  },
});
