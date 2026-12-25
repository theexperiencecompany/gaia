import { StyleSheet, Text, View } from "react-native";
import Svg, { Circle, Line } from "react-native-svg";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { usageColor } from "../usage-color";

const SIZE = 92;
const STROKE = 9;
const RADIUS = (SIZE - STROKE) / 2;
const LENGTH = 2 * Math.PI * RADIUS;

/** The ends of a mark across the ring, this far round it. */
function markAt(percent: number) {
  const angle = (2 * Math.PI * percent) / 100;
  const at = (radius: number) => ({
    x: SIZE / 2 + radius * Math.cos(angle),
    y: SIZE / 2 + radius * Math.sin(angle),
  });
  const inner = at(RADIUS - STROKE / 2);
  const outer = at(RADIUS + STROKE / 2);
  return { x1: inner.x, y1: inner.y, x2: outer.x, y2: outer.y };
}

interface AllowanceRingProps {
  percent: number;
  /** Where an even pace would have it, in percent. */
  pace?: number;
}

/** How much of an allowance is used, as a ring around the number. */
export function AllowanceRing({ percent, pace }: AllowanceRingProps) {
  const colors = useColors();
  const styles = useStyles();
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
      <Svg width={SIZE} height={SIZE} style={ringStyles.ring}>
        <Circle {...circle} stroke={colors.surfaceStrong} />
        {shown > 0 && (
          <Circle
            {...circle}
            stroke={usageColor(percent, colors)}
            strokeLinecap="round"
            strokeDasharray={`${(LENGTH * shown) / 100} ${LENGTH}`}
          />
        )}
        {pace === undefined ? null : (
          <Line
            {...markAt(pace)}
            stroke={colors.contrast}
            strokeWidth={2.5}
            strokeLinecap="round"
          />
        )}
      </Svg>
      <Text style={styles.value}>{shown}%</Text>
    </View>
  );
}

const ringStyles = StyleSheet.create({
  // A circle starts at three o'clock; an allowance fills from the top.
  ring: { position: "absolute", transform: [{ rotate: "-90deg" }] },
});

const useStyles = themedStyles((colors) => ({
  root: {
    width: SIZE,
    height: SIZE,
    alignItems: "center",
    justifyContent: "center",
  },
  value: {
    color: colors.text,
    fontFamily: fonts.semibold,
    fontSize: 20,
    fontVariant: ["tabular-nums"],
  },
}));
