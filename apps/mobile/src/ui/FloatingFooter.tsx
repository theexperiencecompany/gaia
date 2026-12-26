import { Children, type ReactNode } from "react";
import { View } from "react-native";
import { useKeyboardHandler } from "react-native-keyboard-controller";
import Animated, {
  type SharedValue,
  useAnimatedStyle,
  useDerivedValue,
  useSharedValue,
} from "react-native-reanimated";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { EdgeFade } from "./EdgeFade";
import { themedStyles } from "./theme";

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

/** Follows the keyboard itself on every frame, also under a finger that pulls it down. */
export function useFooterSpace(): FooterSpace {
  const rest = Math.max(useSafeAreaInsets().bottom, FOOTER_GAP_BELOW);
  const height = useSharedValue(0);
  const covered = useSharedValue(0);
  const follow = (keyboard: { height: number }) => {
    "worklet";
    covered.set(keyboard.height);
  };
  // Not onStart: on iOS it already has the height the keyboard is going to.
  useKeyboardHandler({ onMove: follow, onInteractive: follow, onEnd: follow }, [
    covered,
  ]);
  const lift = useDerivedValue(() =>
    Math.max(0, covered.get() + FOOTER_GAP_BELOW - rest),
  );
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
  const styles = useStyles();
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

const useStyles = themedStyles((colors) => ({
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
}));
