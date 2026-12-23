import type { ReactNode } from "react";
import { StyleSheet, View } from "react-native";
import Animated, {
  type SharedValue,
  useAnimatedKeyboard,
  useAnimatedStyle,
  useDerivedValue,
  useSharedValue,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { EdgeFade } from "./EdgeFade";

/** Between the footer and whatever is under it: the screen's edge or the keyboard. */
const GAP_BELOW = 10;
const GAP_ABOVE = 12;
const FADE_ABOVE = 32;

export interface FooterSpace {
  /** How tall what floats is, without the gap under it. */
  height: SharedValue<number>;
  /** How far the keyboard has pushed it up. */
  lift: SharedValue<number>;
  rest: number;
}

/**
 * Follows the keyboard on every frame. The call is deprecated for
 * react-native-keyboard-controller, which needs a new native build: swap it in with the next one.
 */
export function useFooterSpace(): FooterSpace {
  const rest = Math.max(useSafeAreaInsets().bottom, GAP_BELOW);
  const keyboard = useAnimatedKeyboard();
  const height = useSharedValue(0);
  const lift = useDerivedValue(() =>
    Math.max(0, keyboard.height.get() + GAP_BELOW - rest),
  );
  return { height, lift, rest };
}

/** The last thing in a thread: room for its end to be read above the footer. */
export function FooterSpacer({ height, lift, rest }: FooterSpace) {
  const style = useAnimatedStyle(() => ({
    height: height.get() + lift.get() + rest + GAP_ABOVE,
  }));
  return <Animated.View style={style} />;
}

interface FloatingFooterProps {
  space: FooterSpace;
  children: ReactNode;
}

/** What floats over the end of a thread: the message box, or the button that stands in for it. */
export function FloatingFooter({
  space: { height, lift, rest },
  children,
}: FloatingFooterProps) {
  const style = useAnimatedStyle(() => ({
    transform: [{ translateY: -lift.get() }],
  }));
  return (
    <Animated.View
      pointerEvents="box-none"
      style={[styles.root, { paddingBottom: rest }, style]}
    >
      {children ? <EdgeFade edge="bottom" /> : null}
      <View
        pointerEvents="box-none"
        onLayout={({ nativeEvent }) => height.set(nativeEvent.layout.height)}
      >
        {children}
      </View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  root: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    paddingHorizontal: 12,
    paddingTop: FADE_ABOVE,
  },
});
