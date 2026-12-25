import { LinearGradient } from "expo-linear-gradient";
import { useEffect, useState } from "react";
import {
  StyleSheet,
  Text,
  type TextProps,
  useWindowDimensions,
  View,
} from "react-native";
import Animated, {
  cancelAnimation,
  Easing,
  useAnimatedStyle,
  useReducedMotion,
  useSharedValue,
  withRepeat,
  withTiming,
} from "react-native-reanimated";
import { themedStyles, useColors } from "./theme";

const SWEEP_MS = 1500;
/** Half the width of the light that passes. */
const LIGHT = 60;

/** A line of text with a light passing over it: something is still going on. Only for text on the page itself. */
export function SweptText(props: TextProps) {
  const styles = useStyles();
  const colors = useColors();
  const isStill = useReducedMotion();
  const { width: screen } = useWindowDimensions();
  const [width, setWidth] = useState(0);
  const passed = useSharedValue(0);
  useEffect(() => {
    if (isStill) return;
    passed.set(
      withRepeat(
        withTiming(1, { duration: SWEEP_MS, easing: Easing.linear }),
        -1,
      ),
    );
    return () => cancelAnimation(passed);
  }, [isStill, passed]);
  // The page's own colour lies over the words, but for a gap that travels along them.
  const style = useAnimatedStyle(() => ({
    transform: [
      { translateX: -screen - LIGHT + passed.get() * (width + 2 * LIGHT) },
    ],
  }));
  return (
    <View style={styles.line}>
      <Text
        {...props}
        onLayout={({ nativeEvent }) => setWidth(nativeEvent.layout.width)}
      />
      {isStill ? null : (
        <Animated.View
          pointerEvents="none"
          style={[styles.veil, { width: 2 * screen }, style]}
        >
          <View style={styles.dim} />
          <LinearGradient
            colors={[colors.bg, colors.bgClear, colors.bg]}
            start={{ x: 0, y: 0 }}
            end={{ x: 1, y: 0 }}
            style={styles.light}
          />
          <View style={styles.dim} />
        </Animated.View>
      )}
    </View>
  );
}

const useStyles = themedStyles((colors) => ({
  line: { alignSelf: "flex-start", maxWidth: "100%", overflow: "hidden" },
  veil: {
    ...StyleSheet.absoluteFill,
    right: undefined,
    flexDirection: "row",
    opacity: 0.5,
  },
  dim: { flex: 1, backgroundColor: colors.bg },
  light: { width: 2 * LIGHT },
}));
