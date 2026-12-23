import {
  LINE_CHOREOGRAPHY,
  useTypedLines,
} from "@gaia/shared/onboarding/hooks/useTypedLines";
import { type ReactNode, useEffect, useState } from "react";
import { AccessibilityInfo, StyleSheet, View } from "react-native";
import Animated, {
  FadeIn,
  FadeInDown,
  interpolate,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withDelay,
  withTiming,
} from "react-native-reanimated";
import { MarkdownRenderer } from "@/components/ui/markdown-renderer";
import { MessageBubble } from "@/features/chat/components/chat/MessageBubble";
import { ThinkingDots } from "@/features/chat/components/chat/ThinkingRow";
import { EASE_OUT, useRehearsal } from "../motion";

/** Waiting longer than this wants words. */
const LATE_AFTER_MS = 4_000;
const RISE = 10;

function useIsLate(isWaiting: boolean, afterMs: number): boolean {
  const [isLate, setIsLate] = useState(false);
  useEffect(() => {
    if (!isWaiting) return;
    const timer = setTimeout(() => setIsLate(true), afterMs);
    return () => clearTimeout(timer);
  }, [isWaiting, afterMs]);
  return isLate;
}

interface LandingProps {
  index: number;
  /** All of it is down, or a tap put it down. */
  isDown: boolean;
  children: ReactNode;
}

/** One line of a turn, coming to rest a beat after the one before. */
function Landing({ index, isDown, children }: LandingProps) {
  const { slowness } = useRehearsal();
  const landed = useSharedValue(isDown ? 1 : 0);
  useEffect(() => {
    const { staggerSeconds, durationSeconds } = LINE_CHOREOGRAPHY;
    landed.set(
      isDown
        ? withTiming(1, { duration: 120 })
        : withDelay(
            index * staggerSeconds * 1000 * slowness,
            withTiming(1, {
              duration: durationSeconds * 1000 * slowness,
              easing: EASE_OUT,
            }),
          ),
    );
  }, [index, isDown, landed, slowness]);
  const style = useAnimatedStyle(() => ({
    opacity: landed.get(),
    transform: [{ translateY: interpolate(landed.get(), [0, 1], [RISE, 0]) }],
  }));
  return <Animated.View style={style}>{children}</Animated.View>;
}

/** GAIA's dots, where its next words will be. */
function DotsBubble({ hasTail }: { hasTail: boolean }) {
  return (
    <MessageBubble hasTail={hasTail}>
      <View style={styles.dots}>
        <ThinkingDots />
      </View>
    </MessageBubble>
  );
}

interface TurnProps {
  /** Null while GAIA is still finding out what to say. */
  lines: readonly string[] | null;
  /** Names the turn: once said, it is never typed out again. */
  revealKey: string;
  /** Said when finding out takes long. */
  waitingLine?: string;
  /** More is coming after these words, so the dots stay under them. */
  isStillWorking?: boolean;
  isHistory?: boolean;
}

/** GAIA's side of a turn. Its dots become the first bubble, and the rest follow. */
export function Turn({
  lines,
  revealKey,
  waitingLine,
  isStillWorking = false,
  isHistory = false,
}: TurnProps) {
  const isStill = useReducedMotion();
  const { slowness } = useRehearsal();
  const phase = useTypedLines(
    lines?.length ?? null,
    revealKey,
    isHistory || isStill,
    slowness,
  );
  const isLate = useIsLate(
    lines === null || isStillWorking,
    LATE_AFTER_MS * slowness,
  );
  const isDown = phase === "done";
  const spoken = isDown && !isHistory ? lines?.join(" ") : undefined;
  useEffect(() => {
    if (spoken) AccessibilityInfo.announceForAccessibility(spoken);
  }, [spoken]);

  const isTyping = phase === "typing" || lines === null;
  const said = isTyping ? [] : lines;
  const hasDotsAfter = isStillWorking && isDown;
  const lateLine =
    isLate && waitingLine ? (
      <Animated.View entering={isStill ? undefined : FadeInDown.duration(260)}>
        <MessageBubble hasTail={false}>
          <MarkdownRenderer content={waitingLine} isStreaming={false} />
        </MessageBubble>
      </Animated.View>
    ) : null;

  return (
    <View style={styles.turn}>
      {isStillWorking ? null : lateLine}
      {/* The first bubble holds the dots, then grows into the words. */}
      <MessageBubble
        hasTail={!hasDotsAfter && said.length <= 1}
        growsMs={isHistory || isStill ? undefined : 240 * slowness}
      >
        {isTyping ? (
          <View
            style={styles.dots}
            accessible
            accessibilityLabel="GAIA is typing"
            testID="onboarding-typing"
          >
            <ThinkingDots />
          </View>
        ) : (
          <Animated.View
            entering={
              isHistory || isStill
                ? undefined
                : FadeIn.delay(90 * slowness).duration(200 * slowness)
            }
          >
            <MarkdownRenderer content={said[0] ?? ""} isStreaming={false} />
          </Animated.View>
        )}
      </MessageBubble>
      {said.slice(1).map((line, index) => (
        <Landing key={line} index={index + 1} isDown={isDown}>
          <MessageBubble hasTail={!hasDotsAfter && index === said.length - 2}>
            <MarkdownRenderer content={line} isStreaming={false} />
          </MessageBubble>
        </Landing>
      ))}
      {isStillWorking ? lateLine : null}
      {hasDotsAfter ? (
        <Animated.View
          entering={isStill ? undefined : FadeInDown.duration(260 * slowness)}
          accessible
          accessibilityLabel="GAIA is working"
        >
          <DotsBubble hasTail />
        </Animated.View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  turn: { gap: 6, paddingHorizontal: 16, paddingTop: 12 },
  dots: { height: 24, justifyContent: "center" },
});
