import {
  LINE_CHOREOGRAPHY,
  useTypedLines,
} from "@gaia/shared/onboarding/hooks/useTypedLines";
import { useEffect } from "react";
import { AccessibilityInfo, StyleSheet, View } from "react-native";
import Animated, {
  FadeInDown,
  useReducedMotion,
} from "react-native-reanimated";
import { AiBubble } from "@/features/chat/components/chat/AiBubble";
import { MessageBubble } from "@/features/chat/components/chat/MessageBubble";
import { ThinkingDots } from "@/features/chat/components/chat/ThinkingRow";

interface PacedTurnProps {
  lines: readonly string[];
  /** Names the turn, so one already shown is never typed out again. */
  revealKey: string;
  /** An earlier turn: just there. */
  isHistory?: boolean;
}

/** GAIA's side of a turn: the dots for a beat, then its bubbles one after another. */
export function PacedTurn({
  lines,
  revealKey,
  isHistory = false,
}: PacedTurnProps) {
  const isStill = useReducedMotion();
  const phase = useTypedLines(lines.length, revealKey, isHistory || isStill);
  const isDone = phase === "done";
  const spoken = lines.join(" ");
  useEffect(() => {
    if (isDone && !isHistory)
      AccessibilityInfo.announceForAccessibility(spoken);
  }, [isDone, isHistory, spoken]);

  if (phase === "typing")
    return (
      <View
        style={styles.turn}
        accessible
        accessibilityLabel="GAIA is typing"
        testID="onboarding-typing"
      >
        <MessageBubble hasTail>
          <View style={styles.dots}>
            <ThinkingDots />
          </View>
        </MessageBubble>
      </View>
    );
  return (
    // A turn cut short by a tap is drawn again, whole, in place of the one still landing.
    <View key={phase} style={styles.turn}>
      {lines.map((line, index) => (
        <Animated.View
          key={line}
          entering={
            isDone
              ? undefined
              : FadeInDown.delay(
                  index * LINE_CHOREOGRAPHY.staggerSeconds * 1000,
                ).duration(LINE_CHOREOGRAPHY.durationSeconds * 1000)
          }
        >
          <AiBubble
            text={line}
            isStreaming={false}
            hasTail={index === lines.length - 1}
          />
        </Animated.View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  turn: { gap: 6, paddingHorizontal: 16 },
  dots: { height: 24, justifyContent: "center" },
});
