import { useEffect } from "react";
import { Text, View } from "react-native";
import Animated, {
  cancelAnimation,
  useAnimatedStyle,
  useSharedValue,
  withDelay,
  withRepeat,
  withSequence,
  withTiming,
} from "react-native-reanimated";
import { fonts, themedStyles, useColors } from "@/ui/theme";

const DIM = 0.25;
/** Every dot's cycle, whatever its delay, so the three stay in step. */
const REST_MS = 300;

function Dot({ delay, color }: { delay: number; color: string }) {
  const styles = useStyles();
  const opacity = useSharedValue(DIM);
  useEffect(() => {
    opacity.set(
      withRepeat(
        withSequence(
          withDelay(delay, withTiming(1, { duration: 380 })),
          withTiming(DIM, { duration: 420 }),
          withDelay(REST_MS - delay, withTiming(DIM, { duration: 0 })),
        ),
        -1,
      ),
    );
    return () => cancelAnimation(opacity);
  }, [delay, opacity]);
  const style = useAnimatedStyle(() => ({ opacity: opacity.get() }));
  return (
    <Animated.View style={[styles.dot, { backgroundColor: color }, style]} />
  );
}

/** Three pulsing dots: GAIA is on it. */
export function ThinkingDots({ color }: { color?: string }) {
  const colors = useColors();
  const styles = useStyles();
  const fill = color ?? colors.accent;
  return (
    <View style={styles.dots}>
      <Dot delay={0} color={fill} />
      <Dot delay={150} color={fill} />
      <Dot delay={300} color={fill} />
    </View>
  );
}

/** Pulsing three-dot indicator with the server's live status line. */
export function ThinkingRow({
  text,
  testID = "thinking-row",
}: {
  text: string;
  testID?: string;
}) {
  const styles = useStyles();
  return (
    <View style={styles.row} testID={testID}>
      <ThinkingDots />
      <Text style={styles.text} numberOfLines={2}>
        {text}
      </Text>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  row: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingHorizontal: 18,
    paddingVertical: 8,
  },
  dots: {
    flexDirection: "row",
    alignItems: "center",
    gap: 4,
  },
  dot: {
    width: 6,
    height: 6,
    borderRadius: 3,
  },
  text: {
    flexShrink: 1,
    color: colors.textSecondary,
    fontFamily: fonts.medium,
    fontSize: 14,
    lineHeight: 19,
  },
}));
