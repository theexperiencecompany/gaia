import type { ReactNode } from "react";
import { Pressable, StyleSheet, type ViewStyle } from "react-native";
import Animated, { LinearTransition } from "react-native-reanimated";
import Svg, { Path } from "react-native-svg";

/** Web's iMessage bubble (base.css): the same fills, radius, padding and tail. */
const THEIRS = "#27272a";
const MINE = "#00bbff";
const TAIL = {
  theirs:
    "M 20 0 L 20 2 A 16 16 0 0 1 4 18 L 0 18 L 0 17.54 A 10 10 0 0 0 7 8 L 7 0 Z",
  mine: "M 0 0 L 0 2 A 16 16 0 0 0 16 18 L 20 18 L 20 17.54 A 10 10 0 0 1 13 8 L 13 0 Z",
};

const AnimatedPressable = Animated.createAnimatedComponent(Pressable);

interface MessageBubbleProps {
  isMine?: boolean;
  /** Only the last bubble of a run points at who said it. */
  hasTail: boolean;
  /** Lists, tables and code have no width of their own, so their bubble takes all there is. */
  isWide?: boolean;
  onHold?: () => void;
  /** Takes this long to grow around new contents, as dots become words. */
  growsMs?: number;
  children: ReactNode;
}

export function MessageBubble({
  isMine = false,
  hasTail,
  isWide = false,
  onHold,
  growsMs,
  children,
}: MessageBubbleProps) {
  const fill = isMine ? MINE : THEIRS;
  const side: ViewStyle = isMine ? { right: -7 } : { left: -7 };
  return (
    <AnimatedPressable
      layout={growsMs ? LinearTransition.duration(growsMs) : undefined}
      onLongPress={onHold}
      accessibilityHint={onHold ? "Hold for actions" : undefined}
      style={[
        styles.bubble,
        { backgroundColor: fill },
        isWide ? styles.wide : styles.fit,
      ]}
    >
      {hasTail && (
        <Svg width={20} height={18} style={[styles.tail, side]}>
          <Path d={isMine ? TAIL.mine : TAIL.theirs} fill={fill} />
        </Svg>
      )}
      {children}
    </AnimatedPressable>
  );
}

const styles = StyleSheet.create({
  bubble: { borderRadius: 20, paddingHorizontal: 16, paddingVertical: 8 },
  fit: { alignSelf: "flex-start" },
  wide: { alignSelf: "stretch" },
  tail: { position: "absolute", bottom: 0 },
});
