import { Children, type ReactNode, useEffect } from "react";
import { Keyboard, Platform, StyleSheet, View } from "react-native";
import Animated, {
  KeyboardState,
  type SharedValue,
  useAnimatedKeyboard,
  useAnimatedStyle,
  useDerivedValue,
  useSharedValue,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { EdgeFade } from "./EdgeFade";
import { colors } from "./theme";

/** Between the footer and whatever is under it: the screen's edge or the keyboard. */
export const FOOTER_GAP_BELOW = 10;
export const FOOTER_GAP_ABOVE = 12;
const FADE_ABOVE = 32;
/** The longer fade of a footer that hides what scrolls under it. */
export const HIDING_FADE = 56;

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
  const rest = Math.max(useSafeAreaInsets().bottom, FOOTER_GAP_BELOW);
  const keyboard = useAnimatedKeyboard();
  const height = useSharedValue(0);
  const announced = useSharedValue(0);
  useEffect(() => {
    if (Platform.OS !== "ios") return;
    const listener = Keyboard.addListener(
      "keyboardWillShow",
      ({ endCoordinates }) => announced.set(endCoordinates.height),
    );
    return () => listener.remove();
  }, [announced]);
  const lift = useDerivedValue(() => {
    const measured = keyboard.height.get();
    // Once it is up, Reanimated measures one of the keyboard's views, which can be shorter than
    // what iOS says it covers.
    const covered =
      keyboard.state.get() === KeyboardState.OPEN
        ? Math.max(measured, announced.get())
        : measured;
    return Math.max(0, covered + FOOTER_GAP_BELOW - rest);
  });
  return { height, lift, rest };
}

/** The last thing in a thread: room for its end to be read above the footer. */
export function FooterSpacer({ height, lift, rest }: FooterSpace) {
  const style = useAnimatedStyle(() => ({
    height: height.get() + lift.get() + rest + FOOTER_GAP_ABOVE,
  }));
  return <Animated.View style={style} />;
}

interface FloatingFooterProps {
  space: FooterSpace;
  /** Told when what floats grows or shrinks. */
  onResize?: (height: number) => void;
  /** How visible its fade is, for a footer that stays mounted while it is away. */
  shown?: SharedValue<number>;
  /** Whether what scrolls is gone by the time it reaches the footer, not seen around it. */
  hidesUnder?: boolean;
  children: ReactNode;
}

/** What floats over the end of a thread: the message box, or the button that stands in for it. */
export function FloatingFooter({
  space: { height, lift, rest },
  onResize,
  shown,
  hidesUnder = false,
  children,
}: FloatingFooterProps) {
  const style = useAnimatedStyle(() => ({
    transform: [{ translateY: -lift.get() }],
  }));
  const fadeStyle = useAnimatedStyle(() => ({ opacity: shown?.get() ?? 1 }));
  const isEmpty = Children.toArray(children).length === 0;
  return (
    <Animated.View
      pointerEvents="box-none"
      style={[
        styles.root,
        { paddingBottom: rest },
        hidesUnder && { paddingTop: HIDING_FADE },
        style,
      ]}
    >
      {/* With nothing floating it stays below the last line at rest, and never dims it. */}
      <Animated.View
        pointerEvents="none"
        style={[
          styles.fade,
          isEmpty && { top: "auto", height: rest },
          fadeStyle,
        ]}
      >
        <EdgeFade
          edge="bottom"
          height={hidesUnder && !isEmpty ? HIDING_FADE : undefined}
        />
        {hidesUnder && !isEmpty ? <View style={styles.solid} /> : null}
      </Animated.View>
      <View
        pointerEvents="box-none"
        onLayout={({ nativeEvent }) => {
          height.set(nativeEvent.layout.height);
          onResize?.(nativeEvent.layout.height);
        }}
      >
        {children}
      </View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  fade: { position: "absolute", top: 0, left: 0, right: 0, bottom: 0 },
  solid: {
    position: "absolute",
    top: HIDING_FADE,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: colors.bg,
  },
  root: {
    position: "absolute",
    left: 0,
    right: 0,
    bottom: 0,
    paddingHorizontal: 12,
    paddingTop: FADE_ABOVE,
  },
});
