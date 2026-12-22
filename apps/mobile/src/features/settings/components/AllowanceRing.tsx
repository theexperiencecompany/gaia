import {
  USAGE_DANGER_THRESHOLD,
  USAGE_WARN_THRESHOLD,
} from "@gaia/shared/constants/usage";
import { StyleSheet, Text, View } from "react-native";
import Svg, { Circle } from "react-native-svg";
import { colors, fonts } from "@/ui/theme";

const SIZE = 92;
const STROKE = 9;
const RADIUS = (SIZE - STROKE) / 2;
const LENGTH = 2 * Math.PI * RADIUS;

/** Blue while there is room, amber near the limit, red at it. */
export function usageColor(percent: number): string {
  if (percent >= USAGE_DANGER_THRESHOLD) return colors.danger;
  return percent >= USAGE_WARN_THRESHOLD ? "#ffb224" : colors.accent;
}

/** How much of an allowance is used, as a ring around the number. */
export function AllowanceRing({ percent }: { percent: number }) {
  const shown = Math.min(100, Math.round(percent));
  const circle = {
    cx: SIZE / 2,
    cy: SIZE / 2,
    r: RADIUS,
    strokeWidth: STROKE,
    fill: "none",
  };
  return (
    <View style={styles.root} accessibilityLabel={`${shown} percent used`}>
      <Svg width={SIZE} height={SIZE} style={styles.ring}>
        <Circle {...circle} stroke={colors.surfaceStrong} />
        {shown > 0 && (
          <Circle
            {...circle}
            stroke={usageColor(percent)}
            strokeLinecap="round"
            strokeDasharray={`${(LENGTH * shown) / 100} ${LENGTH}`}
          />
        )}
      </Svg>
      <Text style={styles.value}>{shown}%</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    width: SIZE,
    height: SIZE,
    alignItems: "center",
    justifyContent: "center",
  },
  // A circle starts at three o'clock; an allowance fills from the top.
  ring: { position: "absolute", transform: [{ rotate: "-90deg" }] },
  value: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 20,
    fontVariant: ["tabular-nums"],
  },
});
