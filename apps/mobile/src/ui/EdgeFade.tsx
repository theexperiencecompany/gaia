import { LinearGradient } from "expo-linear-gradient";
import { StyleSheet } from "react-native";
import { useColors } from "./theme";

interface EdgeFadeProps {
  edge: "top" | "bottom";
  /** Absent fills what holds it. */
  height?: number;
}

/** What scrolls to the edge of the screen goes out softly under what floats there. */
export function EdgeFade({ edge, height }: EdgeFadeProps) {
  const colors = useColors();
  const isTop = edge === "top";
  return (
    <LinearGradient
      pointerEvents="none"
      colors={
        isTop
          ? [colors.bg, colors.bgVeil, colors.bgClear]
          : [colors.bgClear, colors.bgVeil, colors.bg]
      }
      locations={isTop ? [0, 0.72, 1] : [0, 0.45, 1]}
      style={[StyleSheet.absoluteFill, height !== undefined && { height }]}
    />
  );
}
