import { LinearGradient } from "expo-linear-gradient";
import { StyleSheet } from "react-native";
import { colors } from "./theme";

const CLEAR = "rgba(17,17,17,0)";
const ALMOST_SOLID = "rgba(17,17,17,0.94)";

interface EdgeFadeProps {
  edge: "top" | "bottom";
  /** Absent fills what holds it. */
  height?: number;
}

/** What scrolls to the edge of the screen goes out softly under what floats there. */
export function EdgeFade({ edge, height }: EdgeFadeProps) {
  const isTop = edge === "top";
  return (
    <LinearGradient
      pointerEvents="none"
      colors={
        isTop
          ? [colors.bg, ALMOST_SOLID, CLEAR]
          : [CLEAR, ALMOST_SOLID, colors.bg]
      }
      locations={isTop ? [0, 0.72, 1] : [0, 0.45, 1]}
      style={[StyleSheet.absoluteFill, height !== undefined && { height }]}
    />
  );
}
