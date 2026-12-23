import { Text, View } from "react-native";
import Svg, { Circle } from "react-native-svg";
import { fonts, themedStyles, useColors } from "@/ui/theme";
import { usageColor } from "../usage-color";

const SIZE = 92;
const STROKE = 9;
const RADIUS = (SIZE - STROKE) / 2;
const LENGTH = 2 * Math.PI * RADIUS;

/** How much of an allowance is used, as a ring around the number. */
export function AllowanceRing({ percent }: { percent: number }) {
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
      <Svg width={SIZE} height={SIZE} style={styles.ring}>
        <Circle {...circle} stroke={colors.surfaceStrong} />
        {shown > 0 && (
          <Circle
            {...circle}
            stroke={usageColor(percent, colors)}
            strokeLinecap="round"
            strokeDasharray={`${(LENGTH * shown) / 100} ${LENGTH}`}
          />
        )}
      </Svg>
      <Text style={styles.value}>{shown}%</Text>
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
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
}));
