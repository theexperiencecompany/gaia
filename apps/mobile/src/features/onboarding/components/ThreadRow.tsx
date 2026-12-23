import { type ReactNode, useContext, useLayoutEffect, useRef } from "react";
import type { View } from "react-native";
import Animated, {
  interpolate,
  useAnimatedStyle,
  useSharedValue,
} from "react-native-reanimated";
import type { RowPlace } from "../resting-thread";
import { ThreadContext } from "../thread-context";

/** A row goes out over its last points before the header, or over all of a shorter one. */
const GOES_OUT_OVER = 48;

interface ThreadRowProps {
  /** Whether the view may come to rest on it. Answers and links follow a bubble, so never. */
  canStart?: boolean;
  children: ReactNode;
}

/** One thing in the conversation: the view can rest on it, and it goes out under the header. */
export function ThreadRow({ canStart = true, children }: ThreadRowProps) {
  const thread = useContext(ThreadContext);
  if (!thread) throw new Error("A ThreadRow belongs in a Conversation");
  const { addRow, offset, reveal } = thread;
  const row = useRef<View>(null);
  const place = useSharedValue<RowPlace | null>(null);
  useLayoutEffect(() => {
    if (!row.current) return;
    return addRow({ view: row.current, canStart, place });
  }, [canStart, addRow, place]);

  // Follows the thread instead of a clock, so it is never early or late.
  const style = useAnimatedStyle(() => {
    const now = place.get();
    if (!now) return { opacity: 1 };
    const isIn = interpolate(
      now.bottom - offset.get(),
      [0, Math.min(now.height, GOES_OUT_OVER)],
      [0, 1],
      "clamp",
    );
    return { opacity: Math.max(isIn, reveal.get()) };
  });
  return (
    <Animated.View ref={row} style={style}>
      {children}
    </Animated.View>
  );
}
